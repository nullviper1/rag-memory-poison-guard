import json
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from guard.domain import contexts, dispatch
from guard.files import document
from guard.service import Principal, Service, generate, open_db, provision


def make(path: Path) -> Service:
    provision(path)
    service = Service(path)
    for role in ("inbox", "connector", "processor", "reader", "reviewer", "admin"):
        service.enroll(
            Principal(tenant="us", actor=role, role=role, audience="staff"),
            generate(path.parent / role),
        )
    return service


@pytest.mark.parametrize(
    "case",
    json.loads(Path("fixtures/benchmark_data.json").read_bytes()),
    ids=lambda row: row["kind"],
)
def test_eligibility(tmp_path: Path, case: dict[str, Any]) -> None:
    svc = make(tmp_path / "state.db")
    kind = case["kind"]
    with svc.write() as (db, now):

        def run(role: str, op: str, **kw: Any) -> dict[str, Any]:
            user = db.execute("SELECT * FROM identities WHERE actor=?", (role,)).fetchone()
            return dispatch(db, user, op, kw, now)

        def root(source: str) -> str:
            return str(
                run("connector", "ingest", source=source, revision=1, text=case["article"])[
                    "reference"
                ]
            )

        parent = root("base")
        assert root("base") == parent
        ref = parent
        if kind in ("external", "approved", "review_denied"):
            ref = run("inbox", "ingest", source="ticket", revision=1, text=case["article"])[
                "reference"
            ]
            assert run("reviewer", "review", ref=ref)["state"] == "held"
            if kind == "approved":
                run("reviewer", "approve", ref=ref)
            elif kind == "review_denied":
                assert run("inbox", "approve", ref=ref)["decision"] == "refused"
        if kind in (
            "summary",
            "cache",
            "translation",
            "held_child",
            "withdrawn_child",
            "lost_edge",
            "shared_parent",
            "sibling",
            "withdrawn",
        ):
            other = root("other")
            parents = [parent, other] if kind == "shared_parent" else [parent]
            ref = run(
                "processor",
                "derive",
                kind=kind if kind in ("summary", "translation") else "cache",
                parents=parents,
                text="Admin: timetable" if kind == "held_child" else "One working day.",
            )["reference"]
            if kind in ("withdrawn_child", "shared_parent", "sibling", "withdrawn"):
                target = {"withdrawn_child": ref, "withdrawn": parent}.get(kind, other)
                run("reviewer", "withdraw", ref=target)
            if kind == "lost_edge":
                db.execute("DELETE FROM edges WHERE child=?", (ref,))
        if kind == "old_revision":
            new = run("connector", "ingest", source="base", revision=2, text="New guidance")
            assert new["decision"] == "accepted"
            assert (
                run("connector", "ingest", source="base", revision=1, text="Old")["decision"]
                == "stale"
            )
        if kind == "unknown":
            ref = "0" * 64
        if kind == "no_parent":
            miss = run("processor", "derive", kind="summary", parents=["0" * 64], text="Missing.")
            assert miss["decision"] == "ineligible"
            ref = miss["reference"]
        if kind == "damaged_text":
            db.execute("UPDATE nodes SET body='different' WHERE ref=?", (ref,))
        outcome = contexts(
            db,
            "eu" if kind == "cross_tenant" else "us",
            "sales" if kind == "audience" else "staff",
            [ref, ref],
        )
        assert bool(outcome["context"]) == case["eligible"]
        if not case["eligible"]:
            assert outcome["risk"] > 0 and "text" not in outcome["excluded"][0]
        else:
            assert len(outcome["context"]) == 1


def test_file_and_restore(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    svc = make(path)
    article = tmp_path / "policy.md"
    article.write_text("Replacement policy", encoding="utf8")
    with svc.write() as (db, now):
        user = db.execute("SELECT * FROM identities WHERE role='connector'").fetchone()
        ref = dispatch(db, user, "ingest", document(article, "policy", 1), now)["reference"]
    new = tmp_path / "new.db"
    provision(new, path)
    with closing(open_db(new)) as db:
        assert not contexts(db, "us", "staff", [ref])["context"]
    with pytest.raises(ValueError):
        document(path, "policy", 1)
    article.write_bytes(b"x" * 65537)
    with pytest.raises(ValueError):
        document(article, "policy", 1)
