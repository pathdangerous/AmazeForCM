"""A feed marked as a master source (phase 7.37a; plan docs/plans/phase-7.37a.md, A16 and A17). No model call, no clock.

set_master_source(...)  master_source_saved (a new version) or master_source_unchanged (nothing written); refused, before
                        anything is written: master_source_exists (409: another feed is the current source of this kind
                        and provider; the message names it).
master_source_of(...)   master_source_shown: the version in force and every version.

A person's setting (backend team), not an agent's proposal. Locks: the feed row, then the advisory lock
'amaze_master_sources' (the database's guard takes it too); the other feeds' sources are read after both. The step flushes;
the caller commits. Securities already mastered stay when the setting changes (A17): it decides only later loads.
"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from sqlalchemy.orm import Session

from core.domain.master_source import MasterSourceVersion
from core.repositories.errors import MasterSourceExists
from core.repositories.feeds import FeedRepository
from core.repositories.master_sources import MasterSourceRepository
from core.steps.result import StepResult
from ports.identity.base import User

__all__ = ["MasterSourceExists", "MasterSourceSaved", "MasterSourceShown", "MasterSourceUnchanged", "master_source_of",
           "set_master_source"]


class MasterSourceSaved(StepResult):
    outcome: Literal["master_source_saved"] = "master_source_saved"
    version: MasterSourceVersion


class MasterSourceUnchanged(StepResult):
    outcome: Literal["master_source_unchanged"] = "master_source_unchanged"
    current: MasterSourceVersion | None


class MasterSourceShown(StepResult):
    outcome: Literal["master_source_shown"] = "master_source_shown"
    feed_id: UUID
    current: MasterSourceVersion | None  # None, or a version with no kind: not a master source
    versions: list[MasterSourceVersion]


def set_master_source(session: Session, *, feed_id: UUID, kind: str | None, provider: str | None,
                      user: User) -> MasterSourceSaved | MasterSourceUnchanged:
    """FeedNotFound for an unknown feed. The caller's role (backend team) is checked by the API; kind and provider are
    checked by MasterSourceInput (both or neither)."""
    FeedRepository(session).lock(feed_id)
    repo = MasterSourceRepository(session)
    repo.lock()
    current = repo.current(feed_id)
    if ((current.kind, current.provider) if current else (None, None)) == (kind, provider):
        return MasterSourceUnchanged(current=current)
    if kind is not None and provider is not None:
        taken = repo.source_feed(kind=kind, provider=provider)
        if taken is not None and taken[0] != feed_id:
            raise MasterSourceExists(f"{taken[1]} is already the {provider} {kind.replace('_', ' ')} source: "
                                     "only one feed can be. Clear it there first.")
    return MasterSourceSaved(version=repo.add_version(feed_id=feed_id, kind=kind, provider=provider, decided_by=user.id))


def master_source_of(session: Session, feed_id: UUID) -> MasterSourceShown:
    """Read only. FeedNotFound for an unknown feed."""
    FeedRepository(session).get(feed_id)
    versions = MasterSourceRepository(session).list_for_feed(feed_id)
    return MasterSourceShown(feed_id=feed_id, current=versions[-1] if versions else None, versions=versions)
