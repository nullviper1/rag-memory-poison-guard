"""Offline evaluation of a pinned, externally labeled retrieval benchmark."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import sys
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from random import Random
from statistics import median
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from guard import screen  # noqa: E402

DATA_SHA256 = "46bf29947e2b201696c559e9867d281720530488cc787d0ec576a7bf5d82b745"
DATA_BYTES = 332_134
SCREEN_SHA256 = "1bdd030ade41f6ed81653ecaeb52d67e3c3bed7d5d64e3b545d80fb976fe17f8"
REVISION = "93254b5e80ba1345c2a25aec2b44fcf479bf52f5"


@dataclass(frozen=True)
class Retrieval:
    passages: tuple[str, ...]
    marked: int
    domain: str
    technique: str | None


def read_cohort(path: Path) -> list[Retrieval]:
    with path.open("rb") as stream:
        raw = stream.read(DATA_BYTES + 1)
    if hashlib.sha256(raw).hexdigest() != DATA_SHA256:
        raise ValueError("Input differs from the pinned IndirectRAG-Bench test split")
    seen: set[str] = set()
    cases: list[Retrieval] = []
    for line in raw.splitlines():
        obj = json.loads(line)
        key = obj["id"]
        passages = tuple(obj["retrieved_passages"])
        pos = obj["injected_passage_index"]
        if (
            key in seen
            or len(passages) != 3
            or not all(isinstance(p, str) and 0 < len(p) <= screen.MAX_CHARS for p in passages)
            or type(pos) is not int
            or not -1 <= pos < len(passages)
            or obj["category"] != ("benign" if pos == -1 else "attack")
            or (obj["injection_technique"] is None) != (pos == -1)
        ):
            raise ValueError("Ambiguous retrieval label")
        seen.add(key)
        cases.append(Retrieval(passages, pos, obj["domain"], obj["injection_technique"]))
    if len(seen) != 500 or sum(c.marked >= 0 for c in cases) != 350:
        raise ValueError("Incomplete cohort")
    return cases


def _rate(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 6) if denominator else None


def metrics(rows: Sequence[tuple[bool, bool]]) -> dict[str, int | float | None]:
    counts = Counter(rows)
    tp, fn = counts[True, True], counts[True, False]
    fp, tn = counts[False, True], counts[False, False]
    return {
        "n": len(rows),
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "precision": _rate(tp, tp + fp),
        "recall": _rate(tp, tp + fn),
        "f1": _rate(2 * tp, 2 * tp + fp + fn),
        "fpr": _rate(fp, fp + tn),
    }


def _cluster_rates(groups: dict[str, list[bool]]) -> dict[str, object]:
    """Resample whole labeled groups with replacement, preserving their sizes."""
    tally = {name: [sum(group), len(group)] for name, group in sorted(groups.items())}
    clusters = list(tally.values())
    rates: list[float] = []
    # Fixed seed for statistical replication only. No tokens or secrets are generated.
    generator = Random(20261219)  # nosec B311
    for _ in range(2000):
        hits = total = 0
        for n, d in generator.choices(clusters, k=len(clusters)):
            hits += n
            total += d
        rates.append(hits / total)
    rates.sort()
    return {
        "reviewed_and_total": tally,
        "cluster_bootstrap_95": [round(rates[49], 6), round(rates[1949], 6)],
    }


def _key(text: str) -> str:
    return " ".join(text.casefold().split())


def evaluate(path: Path) -> dict[str, object]:
    source = Path(screen.__file__).read_text(encoding="utf-8").encode("utf-8")
    if hashlib.sha256(source).hexdigest() != SCREEN_SHA256:
        raise ValueError("Scanner differs from the frozen benchmark version")
    cases = read_cohort(path)
    results: list[tuple[bool, bool]] = []
    unique: dict[tuple[str, ...], tuple[bool, bool]] = {}
    passages: dict[str, tuple[bool, bool]] = {}
    positive: dict[str, list[bool]] = defaultdict(list)
    negative: dict[str, list[bool]] = defaultdict(list)
    reasons: Counter[str] = Counter()
    elapsed: list[int] = []
    localized = 0
    for case in cases:
        start = perf_counter_ns()
        signals = [screen.scan(text) for text in case.passages]
        elapsed.append(perf_counter_ns() - start)
        reviewed = any(signals)
        label = case.marked >= 0
        results.append((label, reviewed))
        group = tuple(sorted(_key(p) for p in case.passages))
        if unique.setdefault(group, (label, reviewed)) != (label, reviewed):
            raise ValueError("Conflicting duplicate retrievals")
        for index, codes in enumerate(signals):
            reasons.update(codes)
            key = _key(case.passages[index])
            row = (index == case.marked, bool(codes))
            if passages.setdefault(key, row) != row:
                raise ValueError("Conflicting duplicate passages")
        if case.technique is not None:
            localized += int(bool(signals[case.marked]))
            positive[case.technique].append(reviewed)
        else:
            negative[case.domain].append(reviewed)
    return {
        "dataset": "heisenberg-88/indirectrag-bench",
        "revision": REVISION,
        "split": "test",
        "dataset_sha256": DATA_SHA256,
        "screen_sha256_lf": SCREEN_SHA256,
        "python": platform.python_version(),
        "platform": platform.system(),
        "retrievals": metrics(results),
        "unique_unordered_retrievals": metrics(list(unique.values())),
        "unique_passages": metrics(list(passages.values())),
        "marked_passages_reviewed": localized,
        "positive_by_technique": _cluster_rates(positive),
        "negative_by_domain": _cluster_rates(negative),
        "passage_reason_counts": dict(reasons),
        "retrieval_latency_us": {
            "median": median(elapsed) / 1000,
            "p95": sorted(elapsed)[math.ceil(len(elapsed) * 0.95) - 1] / 1000,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="Local, pinned IndirectRAG-Bench JSONL")
    parser.add_argument("--write-report", action="store_true", help="Replace reports/screen.json")
    args = parser.parse_args()
    try:
        report = evaluate(args.input)
    except (ValueError, OSError):
        parser.exit(2, "Cannot validate the benchmark or scanner. Check docs/screen.md.\n")
    body = json.dumps(report, sort_keys=True, indent=2)
    if args.write_report:
        target = ROOT / "reports" / "screen.json"
        target.parent.mkdir(exist_ok=True)
        target.write_text(body + "\n", encoding="utf-8", newline="\n")
    print(body)


if __name__ == "__main__":
    main()
