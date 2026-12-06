"""A drop-folder file-name pattern (phase 7.35; plan docs/plans/phase-7.35.md). No database, no clock.

Tokens {yyyy} (4 digits), {MM} and {dd} (2 digits each), each exactly once; everything else is literal. The whole name must
match, case-insensitively, the extension included. A name whose digits make no real date (2026-02-30) does not match.

A file Amaze stored itself (write_to_dropzone(): <UTC stamp>_<safe name>) is matched on the part after the stamp, with each
run of characters the safe name replaced written as "_" (assumption 4).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

TOKENS = {"yyyy": r"(?P<yyyy>\d{4})", "MM": r"(?P<MM>\d{2})", "dd": r"(?P<dd>\d{2})"}
_PIECE = re.compile(r"\{([^{}]*)\}|[{}]")  # a {token}, or a lone brace
_STAMP = r"\d{8}T\d{12}Z(?:-\d+)?_"  # write_to_dropzone()'s prefix
_UNSAFE_RUN = re.compile(r"([^A-Za-z0-9._-]+)")  # what write_to_dropzone() replaces with "_"


class PatternRefused(ValueError):
    """A pattern that cannot be used. `outcome`: no_date_token, token_twice, unknown_token or path_in_pattern."""

    def __init__(self, outcome: str, message: str):
        super().__init__(message)
        self.outcome = outcome


@dataclass(frozen=True)
class FilePattern:
    text: str
    plain: re.Pattern[str]  # a file dropped into the folder as it is
    stored: re.Pattern[str]  # a file Amaze stored itself


def _safe(literal: str) -> str:
    return "".join("_" if i % 2 else re.escape(part) for i, part in enumerate(_UNSAFE_RUN.split(literal)))


def parse_pattern(text: str) -> FilePattern:
    if "/" in text or "\\" in text:
        raise PatternRefused("path_in_pattern", "A file-name pattern names a file, not a folder: remove / and \\.")
    plain, stored, seen, pos = [], [], [], 0
    for piece in _PIECE.finditer(text):
        literal = text[pos:piece.start()]
        plain.append(re.escape(literal))
        stored.append(_safe(literal))
        name = piece.group(1)
        if name not in TOKENS:
            raise PatternRefused("unknown_token", f"{piece.group(0)!r} is not a token: use {{yyyy}}, {{MM}} and {{dd}}.")
        if name in seen:
            raise PatternRefused("token_twice", f"{{{name}}} is used twice: each date token once.")
        seen.append(name)
        plain.append(TOKENS[name])
        stored.append(TOKENS[name])
        pos = piece.end()
    plain.append(re.escape(text[pos:]))
    stored.append(_safe(text[pos:]))
    missing = [f"{{{t}}}" for t in TOKENS if t not in seen]
    if missing:
        raise PatternRefused("no_date_token", f"The pattern needs the date tokens {{yyyy}}, {{MM}} and {{dd}}; "
                                              f"missing: {', '.join(missing)}.")
    return FilePattern(text=text, plain=re.compile("".join(plain), re.IGNORECASE),
                       stored=re.compile(_STAMP + "".join(stored), re.IGNORECASE))


def match(pattern: FilePattern, name: str) -> date | None:
    """The date in the name, or None when the name does not fit the pattern or its digits are no real date."""
    found = pattern.plain.fullmatch(name) or pattern.stored.fullmatch(name)
    if found is None:
        return None
    try:
        return date(int(found["yyyy"]), int(found["MM"]), int(found["dd"]))
    except ValueError:
        return None
