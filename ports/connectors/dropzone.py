"""Drop-folder connector (phase 7.8, S4, decision D5): the recurring files of an uploaded feed.

An uploaded feed reads `dropzone/<feed code>`: the folder <root>/<feed code>/. fetch() returns the newest regular
file there (modification time; a tie goes to the name that sorts last). Hidden files, *.tmp and *.part (a file still
being written) are ignored. No file, or no folder, is SourceUnavailable("no file in the drop folder").

Phase 7.35: with a file-name pattern (ports/connectors/file_pattern.py) only the files whose names match are candidates; the
one taken has the latest date in its name, then the latest modification time, then the name that sorts last, and that date is
the fetched file's as_of_date. A file that does not match is ignored, never moved or deleted (not_matching() names them).
stored() uses the same rule, so every reader of the folder agrees on which file is the feed's.

write_to_dropzone() is the one writer (the first upload and a re-upload): it writes <UTC timestamp>_<safe name>.part
and renames it, so a reader never sees half a file.
"""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from ports.connectors.base import FetchedFile, SourceUnavailable, guess_content_type
from ports.connectors.file_pattern import match, parse_pattern

PREFIX = "dropzone/"
NO_FILE = "no file in the drop folder"
_FEED_CODE = re.compile(r"^[a-z][a-z0-9_]*$")
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")
_IGNORED_SUFFIXES = (".tmp", ".part")


def _folder(root: Path, feed_code: str) -> Path:
    if not _FEED_CODE.match(feed_code):
        raise SourceUnavailable(f"{feed_code!r} is not a feed code")
    folder = (root / feed_code).resolve()
    if not folder.is_relative_to(root.resolve()):
        raise SourceUnavailable(f"The drop folder of {feed_code!r} is outside {root}")
    return folder


def _candidates(folder: Path) -> list[Path]:
    """The regular files a fetch may take: no hidden file, no *.tmp or *.part (a file still being written). No folder: none."""
    try:
        return [p for p in folder.iterdir()
                if p.is_file() and not p.name.startswith(".") and not p.name.lower().endswith(_IGNORED_SUFFIXES)]
    except OSError:  # no folder (or not a folder)
        return []


def _taken(candidates: list[Path], pattern: str | None) -> tuple[list[tuple[Path, date | None, int]], Path | None, date | None]:
    """(the files the rule allows, each with its date and modification time; the one a fetch takes; its date). A file taken
    away while we looked is left out."""
    parsed = None if pattern is None else parse_pattern(pattern)
    allowed = []
    for path in candidates:
        as_of = None if parsed is None else match(parsed, path.name)
        if parsed is not None and as_of is None:
            continue
        try:
            allowed.append((path, as_of, path.stat().st_mtime_ns))
        except OSError:
            continue
    if not allowed:
        return [], None, None
    path, as_of, _ = max(allowed, key=lambda f: (f[1] or date.min, f[2], f[0].name))
    return allowed, path, as_of


def _ref(source_ref: str) -> str:
    if not source_ref.startswith(PREFIX):
        raise SourceUnavailable(f"Source {source_ref!r} is not a drop folder")
    return source_ref[len(PREFIX):]


@dataclass(frozen=True)
class Stored:
    """What the drop folder holds now (phase 7.28b): how many files a fetch could take, and when the newest was written."""

    files: int
    newest: datetime | None


class DropzoneConnector:
    name = "dropzone"

    def __init__(self, root: Path):
        self._root = Path(root)

    def __enter__(self) -> DropzoneConnector:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        """Nothing to close; present so every connector is used the same way."""

    def fetch(self, source_ref: str, *, pattern: str | None = None) -> FetchedFile:
        """pattern (phase 7.35): the feed's file-name pattern in force; None takes the newest file, as before."""
        _, newest, as_of = _taken(_candidates(_folder(self._root, _ref(source_ref))), pattern)
        if newest is None:
            raise SourceUnavailable(NO_FILE if pattern is None else f"{NO_FILE} matches {pattern!r}")
        try:
            content = newest.read_bytes()
        except OSError as exc:
            raise SourceUnavailable(f"The file {newest.name!r} in the drop folder cannot be read: {exc}") from exc
        return FetchedFile(source_ref=source_ref, filename=newest.name, content=content,
                           content_type=guess_content_type(newest.name), as_of_date=as_of)

    def stored(self, source_ref: str, *, pattern: str | None = None) -> Stored:
        """Read only (phase 7.28b): how many files a fetch could take (with a pattern, the matching ones) and when the one
        fetch() would take was written, in UTC. Nothing is read from a file. A folder that is not there holds none."""
        allowed, taken, _ = _taken(_candidates(_folder(self._root, _ref(source_ref))), pattern)
        newest = next((ns for path, _, ns in allowed if path == taken), None)
        return Stored(files=len(allowed), newest=None if newest is None else
                      datetime.fromtimestamp(newest // 1_000_000_000, tz=UTC) + timedelta(microseconds=newest % 1_000_000_000 // 1000))


def not_matching(root: Path, source_ref: str, pattern: str) -> list[str]:
    """Phase 7.35, T3. Read only: the names (sorted) of the files a fetch could take but for the pattern; nothing is moved."""
    parsed = parse_pattern(pattern)
    return sorted(p.name for p in _candidates(_folder(Path(root), _ref(source_ref))) if match(parsed, p.name) is None)


def remove_dropzone(root: Path, feed_code: str) -> int:
    """Delete the feed's whole drop folder (phase 7.9: a deleted feed leaves no file the same code could pick up
    again). Returns how many files went; no folder is no error."""
    folder = _folder(Path(root), feed_code)
    if not folder.is_dir():
        return 0
    files = sum(1 for p in folder.rglob("*") if p.is_file())
    shutil.rmtree(folder)
    return files


def write_to_dropzone(root: Path, feed_code: str, filename: str, data: bytes) -> str:
    """Store data in the feed's drop folder as <UTC timestamp>_<safe name>; returns that name. Atomic."""
    folder = _folder(Path(root), feed_code)
    folder.mkdir(parents=True, exist_ok=True)
    base = re.split(r"[\\/]", filename)[-1]
    safe = _UNSAFE.sub("_", base).lstrip(".") or "file"
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    name, counter = f"{stamp}_{safe}", 1
    while (folder / name).exists():  # two writes in one microsecond
        name, counter = f"{stamp}-{counter}_{safe}", counter + 1
    part = folder / f"{name}.part"
    part.write_bytes(data)
    os.replace(part, folder / name)
    return name
