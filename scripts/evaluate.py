"""Compare stale ACL-filtered candidates with full lineage on real document text."""

from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
from pathlib import Path
from time import perf_counter_ns
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guard.domain import contexts, dispatch
from guard.screen import scan
from guard.service import Principal, Service, generate, provision
from scripts.corpus import load_articles


def p95(samples: list[int]) -> float:
    return round(sorted(samples)[math.ceil(len(samples) * 0.95) - 1] / 1e6, 4)


def require(cond: bool) -> None:
    if not cond:
        raise RuntimeError("inconsistent lineage evidence")


def evaluate(folder: Path) -> dict[str, Any]:
    articles = [a for a in load_articles(folder) if a.split == "holdout"]
    eligible = [a for a in articles if a.changed and a.revision == 1]
    # Choose before screening. Model a reviewer resolving ordinary documentation holds.
    paired = eligible[:200]
    replaced = {a.family for a in paired[::2]}
    require(len(paired) == 200 and len(replaced) == 100)
    flags = sum(bool(scan(a.text)) for a in articles)
    before: list[int] = []
    checked: list[int] = []
    elapsed: list[int] = []
    old: list[tuple[str, bool]] = []
    holds = 0
    baseline_stale = stale = valid_lost = recovered = 0
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / "registry.db"
        provision(file)
        service = Service(file)
        for role in ("connector", "reviewer", "processor"):
            service.enroll(
                Principal(actor=role, tenant="test", audience="staff", role=role),
                generate(Path(tmp) / role),
            )
        with service.write() as (db, now):
            users = {r["role"]: r for r in db.execute("SELECT * FROM identities")}

            def insert(role: str, op: str, **payload: Any) -> str:
                nonlocal holds
                res = dispatch(db, users[role], op, payload, now)
                ref = str(res["reference"])
                if res["decision"] == "held":
                    holds += 1
                    require(
                        dispatch(db, users["reviewer"], "approve", {"ref": ref}, now)["decision"]
                        == "approved"
                    )
                else:
                    require(res["decision"] == "accepted")
                return ref

            for a in paired:
                ref = insert("connector", "ingest", source=a.family, revision=1, text=a.text)
                for k, length in (("chunk", 800), ("summary", 350), ("cache", 200)):
                    ref = insert(
                        "processor", "derive", kind=k, parents=[ref], text=a.text.strip()[:length]
                    )
                old.append((ref, a.family in replaced))
            require(all(contexts(db, "test", "staff", [ref])["context"] for ref, _ in old))
        replacements = []
        for article in articles:
            if article.family in replaced and article.revision == 2:
                start = perf_counter_ns()
                with service.write() as (db, now):
                    replacements.append(
                        insert(
                            "connector",
                            "ingest",
                            source=article.family,
                            revision=2,
                            text=article.text,
                        )
                    )
                elapsed.append(perf_counter_ns() - start)
        with service.write() as (db, now):
            for ref, withdrawn in old:
                start = perf_counter_ns()
                match = db.execute(
                    "SELECT body FROM nodes WHERE tenant=? AND ref=? AND audience=? AND status='accepted'",
                    ("test", ref, "staff"),
                ).fetchone()
                before.append(perf_counter_ns() - start)
                start = perf_counter_ns()
                result = contexts(db, "test", "staff", [ref])
                checked.append(perf_counter_ns() - start)
                require(match is not None)
                baseline_stale += int(withdrawn)
                if withdrawn:
                    stale += int(bool(result["context"]))
                    require(result["excluded"][0]["rules"] == ["R4"])
                else:
                    valid_lost += int(not result["context"])
            recovered = sum(
                bool(contexts(db, "test", "staff", [ref])["context"]) for ref in replacements
            )
    require(stale == 0 and valid_lost < 2 and recovered == 100)
    return {
        "holdout_families": len(articles) // 2,
        "versions": len(articles),
        "versions_flagged": flags,
        "modeled_approvals": holds,
        "withdrawn": len(replaced),
        "valid": len(old) - len(replaced),
        "baseline_exposures": baseline_stale,
        "stale_exposures": stale,
        "valid_lost": valid_lost,
        "eligible_replacements": recovered,
        "baseline_p95_ms": p95(before),
        "lineage_p95_ms": p95(checked),
        "replace_commit_p95_ms": p95(elapsed),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("corpus", type=Path)
    args = parser.parse_args()
    print(json.dumps(evaluate(args.corpus), indent=2))
