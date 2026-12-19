"""Immutable, tenant-local evidence graph and context gate."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
from pathlib import Path
from typing import Annotated, Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from .screen import scan

ROLES = {"admin", "connector", "inbox", "processor", "reviewer", "reader"}
SCHEMA = """
CREATE TABLE nodes(
 tenant TEXT,ref TEXT,kind TEXT,source TEXT,revision INTEGER,author TEXT,
 audience TEXT,body TEXT,sha TEXT,status TEXT,signals TEXT,depth INTEGER,
 arity INTEGER,created INTEGER,PRIMARY KEY(tenant,ref));
CREATE UNIQUE INDEX revisions ON nodes(tenant,author,source,revision) WHERE kind='source';
CREATE TABLE edges(tenant TEXT,child TEXT,parent TEXT,PRIMARY KEY(tenant,child,parent),
 FOREIGN KEY(tenant,child) REFERENCES nodes(tenant,ref),
 FOREIGN KEY(tenant,parent) REFERENCES nodes(tenant,ref));
CREATE INDEX reverse_edges ON edges(tenant,parent);
CREATE TABLE outbox(id INTEGER PRIMARY KEY,tenant TEXT,ref TEXT,UNIQUE(tenant,ref));
CREATE TABLE reviews(tenant TEXT,ref TEXT,reviewer TEXT,at INTEGER,decision TEXT);
"""
Ref = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Text = Annotated[str, Field(min_length=1, max_length=16384)]


class Input(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Source(Input):
    source: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,100}$")
    revision: int = Field(gt=0, lt=2**53)
    text: Text


class Derived(Input):
    kind: Literal["chunk", "summary", "translation", "cache"]
    parents: list[Ref] = Field(min_length=1, max_length=12)
    text: Text


class Pointer(Input):
    ref: Ref


class Selection(Input):
    refs: list[Ref] = Field(min_length=1, max_length=32)


class Query(Input):
    text: Text
    limit: int = Field(default=5, ge=1, le=16)


class Batch(Input):
    size: int = Field(default=8, ge=1, le=32)


class VectorStore(Protocol):
    def ensure(self) -> None: ...
    def put(self, tenant: str, ref: str, text: str) -> None: ...
    def remove(self, tenant: str, ref: str) -> None: ...
    def search(self, tenant: str, text: str, limit: int) -> list[str]: ...


WEIGHTS = {"R1": 25, "R2": 30, "R3": 35, "R4": 40, "R5": 45}


def result(
    decision: str, ref: str = "", rules: tuple[str, ...] = (), **extra: Any
) -> dict[str, Any]:
    return {
        "decision": decision,
        "reference": ref,
        "rules": list(rules),
        "risk": min(100, sum(WEIGHTS[x] for x in rules)),
        **extra,
    }


def reset_after_restore(db: sqlite3.Connection) -> None:
    # A backup can predate a withdrawal. Require source re-import under new identities.
    db.execute("UPDATE nodes SET status='retired'")
    db.execute("INSERT OR IGNORE INTO outbox(tenant,ref) SELECT tenant,ref FROM nodes")


def resolve(
    db: sqlite3.Connection, tenant: str, ref: str, audience: str | None
) -> tuple[sqlite3.Row | None, tuple[str, ...]]:
    rows = db.execute(
        """WITH RECURSIVE ancestry(ref) AS (
      SELECT ? UNION SELECT e.parent FROM edges e JOIN ancestry a ON e.child=a.ref WHERE e.tenant=?
    ) SELECT a.ref AS expected,n.*, (SELECT count(*) FROM edges e WHERE e.tenant=? AND e.child=a.ref) AS links
      FROM ancestry a LEFT JOIN nodes n ON n.tenant=? AND n.ref=a.ref""",
        (ref, tenant, tenant, tenant),
    )
    chosen = None
    reasons: set[str] = set()
    for row in rows:
        if (
            row["ref"] is None
            or row["arity"] != row["links"]
            or (row["kind"] != "source" and not row["links"])
        ):
            reasons.add("R5")
            continue
        if row["ref"] == ref:
            chosen = row
        if audience and row["audience"] != audience:
            reasons.add("R3")
        if row["status"] == "retired":
            reasons.add("R4")
        elif row["status"] == "held":
            reasons.update(json.loads(row["signals"])["rules"] or ["R5"])
        elif row["status"] != "accepted":
            reasons.add("R5")
        if hashlib.sha256(row["body"].encode()).hexdigest() != row["sha"]:
            reasons.add("R5")
    if chosen is None:
        reasons.add("R5")
    return chosen, tuple(sorted(reasons))


def contexts(db: sqlite3.Connection, tenant: str, audience: str, refs: list[str]) -> dict[str, Any]:
    visible = []
    held = []
    for ref in dict.fromkeys(refs):
        node, reasons = resolve(db, tenant, ref, audience)
        if node is None or reasons:
            held.append(result("excluded", ref, reasons))
        else:
            visible.append(
                {"ref": ref, "kind": node["kind"], "text": node["body"], "depth": node["depth"]}
            )
    rules = tuple(sorted({rule for denied in held for rule in denied["rules"]}))
    return result("assembled" if visible else "empty", "", rules, context=visible, excluded=held)


def invalidate(db: sqlite3.Connection, tenant: str, ref: str, now: int, actor: str) -> int:
    db.execute("UPDATE nodes SET status='retired' WHERE tenant=? AND ref=?", (tenant, ref))
    db.execute("INSERT INTO reviews VALUES(?,?,?,?,?)", (tenant, ref, actor, now, "retired"))
    descendants = db.execute(
        """WITH RECURSIVE affected(ref) AS (
    SELECT ? UNION SELECT child FROM edges JOIN affected ON parent=affected.ref WHERE tenant=?)
    SELECT ref FROM affected""",
        (ref, tenant),
    ).fetchall()
    db.executemany(
        "INSERT OR IGNORE INTO outbox(tenant,ref) VALUES(?,?)",
        ((tenant, row[0]) for row in descendants),
    )
    return len(descendants)


def ingest(
    db: sqlite3.Connection, user: sqlite3.Row, item: Source | Derived, now: int
) -> dict[str, Any]:
    tenant, actor, group = user["tenant"], user["actor"], user["audience"]
    if not item.text.strip() or "\x00" in item.text:
        return result("invalid", "", ("R5",))
    sha = hashlib.sha256(item.text.encode()).hexdigest()
    parents: list[str] = []
    depth = 0
    kind = "source"
    source = None
    rev = None
    if isinstance(item, Source):
        source, rev = item.source, item.revision
        last = db.execute(
            "SELECT * FROM nodes WHERE tenant=? AND author=? AND source=? ORDER BY revision DESC LIMIT 1",
            (tenant, actor, source),
        ).fetchone()
        if last:
            if last["revision"] == rev and last["sha"] == sha:
                return result("duplicate", last["ref"])
            if last["revision"] >= rev:
                return result("stale", "", ("R4",))
            invalidate(db, tenant, last["ref"], now, actor)
    else:
        kind = item.kind
        parents = sorted(set(item.parents))
        if len(parents) != len(item.parents):
            return result("invalid", "", ("R5",))
        for ref in parents:
            row, errors = resolve(db, tenant, ref, group)
            if row is None or errors:
                return result("ineligible", ref, errors)
            depth = max(depth, row["depth"] + 1)
        if depth > 16:
            return result("too_deep", "", ("R5",))
    identity = [tenant, actor, group, source, rev, kind, sha, parents]
    ref = hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()
    if db.execute("SELECT 1 FROM nodes WHERE tenant=? AND ref=?", (tenant, ref)).fetchone():
        return result("duplicate", ref)
    cues = scan(item.text)
    rules = []
    if user["role"] == "inbox":
        rules.append("R1")
    if cues:
        rules.append("R2")
    state = "held" if rules else "accepted"
    signals = json.dumps({"rules": rules, "signals": cues})
    db.execute(
        "INSERT INTO nodes VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            tenant,
            ref,
            kind,
            source,
            rev,
            actor,
            group,
            item.text,
            sha,
            state,
            signals,
            depth,
            len(parents),
            now,
        ),
    )
    db.executemany("INSERT INTO edges VALUES(?,?,?)", ((tenant, ref, p) for p in parents))
    if state == "accepted":
        db.execute("INSERT INTO outbox(tenant,ref) VALUES(?,?)", (tenant, ref))
    return result(state, ref, tuple(rules), signals=list(cues), depth=depth)


def drain(db: sqlite3.Connection, tenant: str, index: VectorStore, size: int) -> dict[str, Any]:
    index.ensure()
    updates = 0
    for task in db.execute(
        "SELECT * FROM outbox WHERE tenant=? ORDER BY id LIMIT ?", (tenant, size)
    ).fetchall():
        row, errors = resolve(db, tenant, task["ref"], None)
        if row is None or errors:
            index.remove(tenant, task["ref"])
        else:
            index.put(tenant, task["ref"], row["body"])
        db.execute("DELETE FROM outbox WHERE id=?", (task["id"],))
        updates += 1
    pending = db.execute("SELECT count(*) FROM outbox WHERE tenant=?", (tenant,)).fetchone()[0]
    return result("synced", processed=updates, pending=pending)


def dispatch(
    db: sqlite3.Connection, user: sqlite3.Row, op: str, data: dict[str, Any], now: int
) -> dict[str, Any]:
    tenant, actor, role, group = user["tenant"], user["actor"], user["role"], user["audience"]
    if op == "ingest" and role in ("connector", "inbox"):
        return ingest(db, user, Source.model_validate(data), now)
    if op == "derive" and role == "processor":
        return ingest(db, user, Derived.model_validate(data), now)
    if op == "context" and role == "reader":
        return contexts(db, tenant, group, Selection.model_validate(data).refs)
    if op == "rebuild" and role == "admin":
        db.execute(
            "INSERT OR IGNORE INTO outbox(tenant,ref) SELECT tenant,ref FROM nodes WHERE tenant=?",
            (tenant,),
        )
        return result("queued")
    if (op == "sync" and role == "admin") or (op == "search" and role == "reader"):
        from .vector import Index, VectorError

        try:
            index = Index(os.environ.get("VECTOR_URL", "http://127.0.0.1:6333"))
            if op == "sync":
                return drain(db, tenant, index, Batch.model_validate(data).size)
            query = Query.model_validate(data)
            refs = index.search(tenant, query.text, min(64, query.limit * 4))
            output = contexts(db, tenant, group, refs)
            output["context"] = output["context"][: query.limit]
            return output
        except VectorError as exc:
            raise sqlite3.OperationalError("index unavailable") from exc
    if op in ("withdraw", "approve", "review") and role in ("admin", "reviewer"):
        ref = Pointer.model_validate(data).ref
        row = db.execute("SELECT * FROM nodes WHERE tenant=? AND ref=?", (tenant, ref)).fetchone()
        if not row or row["audience"] != group and role != "admin":
            return result("refused", ref, ("R3",))
        if op == "withdraw":
            return result("retired", ref, affected=invalidate(db, tenant, ref, now, actor))
        if op == "review":
            return result(
                "review",
                ref,
                state=row["status"],
                preview=ascii(row["body"][:240]),
                sha=row["sha"],
                signals=json.loads(row["signals"]),
                revision=row["revision"],
                author=row["author"],
            )
        if role != "reviewer" or row["status"] != "held" or row["author"] == actor:
            return result("refused", ref, ("R3",))
        db.execute("UPDATE nodes SET status='accepted' WHERE tenant=? AND ref=?", (tenant, ref))
        db.execute("INSERT INTO reviews VALUES(?,?,?,?,?)", (tenant, ref, actor, now, "accepted"))
        db.execute("INSERT OR IGNORE INTO outbox(tenant,ref) VALUES(?,?)", (tenant, ref))
        return result("approved", ref)
    return result("refused", "", ("R3",))


def demo() -> None:
    from .service import Principal, Service, provision

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "demo.db"
        provision(path)
        svc = Service(path)
        for name in ("inbox", "connector", "processor", "reader", "reviewer"):
            from .service import generate

            svc.enroll(
                Principal(tenant="demo", actor=name, role=name, audience="help"),
                generate(Path(tmp) / name),
            )
        with svc.write() as (db, now):

            def run(role: str, op: str, **data: Any) -> dict[str, Any]:
                u = db.execute("SELECT * FROM identities WHERE actor=?", (role,)).fetchone()
                return dispatch(db, u, op, data, now)

            external = run(
                "inbox",
                "ingest",
                source="ticket",
                revision=1,
                text="A customer asked about refunds.",
            )
            print("Incoming ticket", external["decision"], external["rules"][0])
            original = run(
                "connector", "ingest", source="refund", revision=1, text="Refunds take ten days."
            )["reference"]
            parent = original
            for kind in ("chunk", "summary", "cache"):
                parent = run(
                    "processor",
                    "derive",
                    kind=kind,
                    parents=[parent],
                    text="Allow ten days for a refund.",
                )["reference"]
            other = run(
                "connector", "ingest", source="delivery", revision=1, text="Delivery takes a day."
            )["reference"]

            def show(label: str) -> None:
                outcome = run("reader", "context", refs=[parent, other])
                print(
                    label,
                    [e["kind"] for e in outcome["context"]],
                    "excluded",
                    len(outcome["excluded"]),
                )

            show("Before")
            print("Withdrawn branch size", run("reviewer", "withdraw", ref=original)["affected"])
            show("After ")
