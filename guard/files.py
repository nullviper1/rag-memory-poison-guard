"""Host-selected Markdown or plain text. The file cannot select trust or audience."""

from pathlib import Path

from .domain import Source


def document(path: Path, source: str, revision: int) -> dict[str, object]:
    if path.suffix.lower() not in {".md", ".txt"} or path.is_symlink() or not path.is_file():
        raise ValueError("expected a local text file")
    with path.open("rb") as f:
        raw = f.read(65537)
    if len(raw) > 65536:
        raise ValueError("split large files before import")
    return Source(source=source, revision=revision, text=raw.decode("utf-8-sig")).model_dump()
