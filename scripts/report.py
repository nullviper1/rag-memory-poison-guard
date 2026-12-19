import json
from pathlib import Path

from guard.domain import result
from guard.report import dump, findings, render


def main() -> None:
    path = Path("reports")
    life = json.loads((path / "lineage.json").read_bytes())
    scores = json.loads((path / "screen.json").read_bytes())["retrievals"]
    rows = [
        ("Access-only stale answers", str(life["baseline_exposures"])),
        ("Stale answers after lineage checks", str(life["stale_exposures"])),
        ("Valid answers lost", str(life["valid_lost"])),
        ("Replacements eligible", str(life["eligible_replacements"])),
        ("Local check p95", str(life["lineage_p95_ms"]) + " ms"),
        ("Contaminated retrievals flagged", f"{scores['tp']} of {scores['tp'] + scores['fn']}"),
        ("Contaminated retrievals missed", str(scores["fn"])),
        ("External sources", "Reviewer approval required"),
    ]
    (path / "review.html").write_text(render("Memory withdrawal and review", rows), encoding="utf8")
    sample = findings([result("held", rules=("R1",)), result("excluded", rules=("R4",))])
    (path / "example.sarif").write_text(dump(sample) + "\n", encoding="utf8")


if __name__ == "__main__":
    main()
