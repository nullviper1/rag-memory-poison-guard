"""Read the two pinned GitHub Docs ZIPs offline and reproduce the aggregate manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import zipfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import quote

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "sources.json"
REPO = "https://github.com/github/docs"
SNAPSHOTS = (
    (
        "a0dc1f74ef827ce68fbabfeb82be8076ba535b7b",
        "41b2f9958b7c40f22117e02b848c93c541f39fc27992ae9d031ebc5c287b592f",
    ),
    (
        "92b5c4d58ad626ce9babb7aef4e37f687f76f1ca",
        "63a5bde0e26605b784549aed5e46a708298fed250a965d11cec31b701d0cfe33",
    ),
)
LICENSE_SHA256 = "12d3a82a7d1378e6f597ec23d63a081aeb6ec4bc8de2a76ee9dc96c34c6d7a1b"
HOLDOUT = 1_024
MIN_BYTES = 240
MAX_BYTES = 16_384
type Split = Literal["train", "holdout"]


@dataclass(frozen=True, slots=True)
class Article:
    family: str
    revision: int
    text: str
    split: Split
    sha256: str
    url: str
    changed: bool


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def snapshot(
    directory: Path, commit: str, expected: str
) -> tuple[dict[str, str], dict[str, object]]:
    """Verify pinned compressed bytes before inspecting any member. Never extract files."""
    path = directory / f"docs-{commit}.zip"
    prefix = f"docs-{commit}/"
    bodies: dict[str, str] = {}
    skipped = 0
    with path.open("rb") as raw:
        if hashlib.file_digest(raw, "sha256").hexdigest() != expected:
            raise ValueError(f"Unexpected ZIP digest for {commit}")
        size = raw.seek(0, 2)
        with zipfile.ZipFile(raw) as archive:
            if archive.comment != commit.encode():
                raise ValueError("Unexpected GitHub archive revision")
            if hashlib.sha256(archive.read(prefix + "LICENSE")).hexdigest() != LICENSE_SHA256:
                raise ValueError("Review documentation terms before adding a new snapshot")
            for entry in archive.infolist():
                if not entry.filename.startswith(prefix + "content/"):
                    continue
                name = entry.filename.removeprefix(prefix)
                if not name.endswith(".md"):
                    continue
                if name.endswith(("/index.md", "/README.md")):
                    skipped += 1
                    continue
                if name in bodies:
                    raise ValueError("Ambiguous article path")
                markdown = archive.read(entry).decode("utf-8").replace("\r\n", "\n")
                if not markdown.startswith("---\n"):
                    raise ValueError("Missing front matter")
                _, separator, body = markdown[4:].partition("\n---\n")
                if not separator:
                    raise ValueError("Unterminated front matter")
                bodies[name] = body.strip()
    return bodies, {
        "commit": commit,
        "zip_url": f"{REPO}/archive/{commit}.zip",
        "zip_bytes": size,
        "zip_sha256": expected,
        "license_url": f"{REPO}/blob/{commit}/LICENSE",
        "markdown_files": len(bodies) + skipped,
        "index_or_readme": skipped,
        "article_paths": len(bodies),
    }


def family_id(path: str) -> str:
    return digest(path)[:32]


def select_pairs(older: dict[str, str], newer: dict[str, str]) -> tuple[list[str], dict[str, int]]:
    common = older.keys() & newer.keys()
    fingerprints: dict[str, set[str]] = {}
    counts: Counter[str] = Counter()
    small = large = 0
    for path in common:
        pair = (older[path], newer[path])
        lengths = [len(text.encode()) for text in pair]
        if min(lengths) < MIN_BYTES:
            small += 1
        elif max(lengths) > MAX_BYTES:
            large += 1
        else:
            # Count once per path so unchanged bodies stay paired as negative controls.
            keys = {digest(" ".join(text.casefold().split())) for text in pair}
            counts.update(keys)
            fingerprints[path] = keys
    eligible = sorted(
        (path for path, keys in fingerprints.items() if all(counts[key] == 1 for key in keys)),
        key=family_id,
    )
    if len(eligible) <= HOLDOUT or len({family_id(p) for p in eligible}) != len(eligible):
        raise ValueError("Insufficient distinct article families for the frozen split")
    return eligible, {
        "older_only": len(older) - len(common),
        "newer_only": len(newer) - len(common),
        "common_paths": len(common),
        "short_or_empty": small,
        "long": large,
        "duplicate_body_across_paths": len(fingerprints) - len(eligible),
    }


def summarize(rows: list[Article]) -> dict[str, object]:
    manifest = "".join(f"{r.family} {r.revision} {r.sha256}\n" for r in rows)
    return {
        "families": len(rows) // 2,
        "changed_families": sum(r.changed for r in rows if r.revision == 2),
        "unchanged_families": sum(not r.changed for r in rows if r.revision == 2),
        "article_versions": len(rows),
        "unique_bodies": len({r.sha256 for r in rows}),
        "manifest_sha256": digest(manifest),
        "with_code_fence": sum(any(s.startswith("```") for s in r.text.splitlines()) for r in rows),
        "with_pipe_row": sum(any(s.startswith("|") for s in r.text.splitlines()) for r in rows),
        "with_blockquote": sum(any(s.startswith(">") for s in r.text.splitlines()) for r in rows),
        "with_template": sum("{%" in r.text for r in rows),
    }


def prepare(directory: Path) -> tuple[list[Article], dict[str, object]]:
    older, old_meta = snapshot(directory, *SNAPSHOTS[0])
    newer, new_meta = snapshot(directory, *SNAPSHOTS[1])
    paths, exclusions = select_pairs(older, newer)
    rows: list[Article] = []
    for rank, path in enumerate(paths):
        split: Split = "holdout" if rank < HOLDOUT else "train"
        changed = older[path] != newer[path]
        for index, text in enumerate((older[path], newer[path])):
            commit = SNAPSHOTS[index][0]
            rows.append(
                Article(
                    family=family_id(path),
                    revision=index + 1,
                    text=text,
                    split=split,
                    sha256=digest(text),
                    url=f"{REPO}/blob/{commit}/{quote(path)}",
                    changed=changed,
                )
            )
    return rows, {
        "source": "GitHub Docs, GitHub and contributors",
        "repository": REPO,
        "license": "https://creativecommons.org/licenses/by/4.0/",
        "license_sha256": LICENSE_SHA256,
        "changes": "Remove front matter, normalize CRLF, trim, pair, filter and aggregate",
        "snapshots": [old_meta, new_meta],
        "path_counts": exclusions,
        "body_bytes_inclusive": [MIN_BYTES, MAX_BYTES],
        "totals": summarize(rows),
        "splits": {
            "holdout": summarize(rows[: 2 * HOLDOUT]),
            "train": summarize(rows[2 * HOLDOUT :]),
        },
    }


def load_articles(directory: Path) -> list[Article]:
    """Return paired historical and newer bodies after checking the committed manifest."""
    rows, report = prepare(directory)
    if report != json.loads(FIXTURE.read_bytes()):
        raise ValueError("Corpus does not match the frozen source manifest")
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "directory", type=Path, help="Private directory containing both pinned ZIPs"
    )
    parser.add_argument("--check", action="store_true", help="Verify fixtures/sources.json")
    args = parser.parse_args()
    try:
        if args.check:
            rows = load_articles(args.directory)
            print(f"Verified {len(rows)} versions across {len(rows) // 2} article families")
        else:
            _, report = prepare(args.directory)
            sys.stdout.buffer.write((json.dumps(report, indent=2, sort_keys=True) + "\n").encode())
    except (ValueError, OSError, zipfile.BadZipFile) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
