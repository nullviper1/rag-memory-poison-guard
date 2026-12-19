"""Check the frozen aggregate evidence without retrieving any dataset text."""

import json
from hashlib import sha256
from pathlib import Path

from guard import screen


def main() -> None:
    root = Path("reports")
    row = json.loads((root / "screen.json").read_bytes())
    digest = sha256(Path(str(screen.__file__)).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    if row["screen_sha256_lf"] != digest:
        raise RuntimeError("scanner version changed")
    scores = row["retrievals"]
    if sum(scores[k] for k in ("tp", "tn", "fp", "fn")) != 500 or scores["fn"] != 138:
        raise RuntimeError("review frozen evaluation")
    lineage = json.loads((root / "lineage.json").read_bytes())
    if (
        lineage["withdrawn"] != 100
        or lineage["stale_exposures"]
        or lineage["valid_lost"] >= 2
        or lineage["eligible_replacements"] != 100
    ):
        raise RuntimeError("withdrawal acceptance gate")
    print("Screen version, labeled cohorts and withdrawal report verified")


if __name__ == "__main__":
    main()
