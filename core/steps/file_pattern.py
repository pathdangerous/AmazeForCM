"""A drop-folder feed's file-name pattern (phase 7.35; plan docs/plans/phase-7.35.md). No model call, no clock of its own.

set_file_pattern(...)   file_pattern_saved (a new version) or pattern_unchanged (nothing written); refused before anything is
                        written (422): no_date_token, token_twice, unknown_token, path_in_pattern, not_a_drop_folder.
file_pattern_of(...)    file_pattern_shown: the version in force and every version. The API adds `not_matching` (the drop
                        folder's files the pattern ignores), listed after the read with no database connection held.

A pattern is a person's setting (backend team), not an agent's proposal. The feed row is locked first, then the next version is
read. The step flushes; the caller commits.
"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from sqlalchemy.orm import Session

from core.domain.file_pattern import FilePatternVersion
from core.repositories.feeds import FeedRepository
from core.repositories.file_patterns import FilePatternRepository
from core.steps.errors import StepInputError
from core.steps.result import StepResult
from ports.connectors.file_pattern import PatternRefused, parse_pattern
from ports.identity.base import User


class FilePatternRefused(StepInputError):
    outcome = "file_pattern_refused"


class NoDateToken(FilePatternRefused):
    outcome = "no_date_token"


class TokenTwice(FilePatternRefused):
    outcome = "token_twice"


class UnknownToken(FilePatternRefused):
    outcome = "unknown_token"


class PathInPattern(FilePatternRefused):
    outcome = "path_in_pattern"


class NotADropFolder(FilePatternRefused):
    outcome = "not_a_drop_folder"


_REFUSALS = {c.outcome: c for c in (NoDateToken, TokenTwice, UnknownToken, PathInPattern)}


class FilePatternSaved(StepResult):
    outcome: Literal["file_pattern_saved"] = "file_pattern_saved"
    version: FilePatternVersion


class PatternUnchanged(StepResult):
    outcome: Literal["pattern_unchanged"] = "pattern_unchanged"
    current: FilePatternVersion | None


class FilePatternShown(StepResult):
    outcome: Literal["file_pattern_shown"] = "file_pattern_shown"
    feed_id: UUID
    current: FilePatternVersion | None  # None, or a version with no pattern: the newest file is taken, as before 7.35
    versions: list[FilePatternVersion]
    not_matching: list[str] = []  # set by the API after the read


def set_file_pattern(session: Session, *, feed_id: UUID, pattern: str | None, user: User) -> FilePatternSaved | PatternUnchanged:
    """FeedNotFound for an unknown feed. The caller's role (backend team) is checked by the API."""
    feed = FeedRepository(session).lock(feed_id)
    if feed.connector != "dropzone":
        raise NotADropFolder(f"{feed.code} does not read a drop folder: only a drop-folder feed has a file-name pattern.")
    wanted = (pattern or "").strip() or None
    if wanted is not None:
        try:
            parse_pattern(wanted)
        except PatternRefused as exc:
            raise _REFUSALS[exc.outcome](str(exc)) from None
    repo = FilePatternRepository(session)
    current = repo.current(feed_id)
    if (current.pattern if current else None) == wanted:
        return PatternUnchanged(current=current)
    return FilePatternSaved(version=repo.add_version(feed_id=feed_id, pattern=wanted, decided_by=user.id))


def file_pattern_of(session: Session, feed_id: UUID) -> FilePatternShown:
    """Read only. FeedNotFound for an unknown feed."""
    FeedRepository(session).get(feed_id)
    versions = FilePatternRepository(session).list_for_feed(feed_id)
    return FilePatternShown(feed_id=feed_id, current=versions[-1] if versions else None, versions=versions)
