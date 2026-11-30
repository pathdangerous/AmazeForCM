"""Suggested defects (phase 7.25, T4; plan docs/plans/phase-7.25.md, assumption 15). Code only: no model call, nothing is raised.

suggest_defects()     for each registered or paused feed: a group referred to the provider (7.14), a recurring pattern (7.15), 2 or
                      more missed deliveries in the last 7 days, and a rule that still fails the newest 3 or more loads in a row.
                      Each is a source that defect_sources.py can build evidence for, so Raise is the ordinary raise. Hidden while a
                      defect is open on the source, and once dismissed for its marker (the newest occurrence it was about): a newer
                      occurrence has a new marker and may be suggested again.
dismiss_suggestion()  a person's "not a defect, stop showing this": one `defect_dismissals` row, once per source and marker.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from core.domain.defect import OPEN_STATUSES, SourceKind
from core.repositories.defects import DefectRepository
from core.repositories.feeds import FeedRepository
from core.steps.defect_sources import MISSED_DAYS, MISSED_MIN, RULE_FAILURE_RUN, missed_deliveries, rule_failure_runs
from core.steps.errors import DefectTextRefused
from core.steps.patterns import find_patterns, referred_groups
from core.steps.result import StepResult
from ports.config import Settings
from ports.identity.base import User


class Suggestion(BaseModel):
    model_config = ConfigDict(frozen=True)

    source_kind: SourceKind
    source_ref: str
    marker: str  # the newest occurrence this is about; "" for a source with only one
    feed_id: UUID
    feed_code: str
    rule_key: str | None
    title: str
    reason: str


class SuggestionsFound(StepResult):
    outcome: Literal["suggestions_found"] = "suggestions_found"
    suggestions: list[Suggestion]


class NoSuggestions(StepResult):
    outcome: Literal["no_suggestions"] = "no_suggestions"


SuggestionsResult = Annotated[SuggestionsFound | NoSuggestions, Field(discriminator="outcome")]


class SuggestionDismissed(StepResult):
    outcome: Literal["suggestion_dismissed"] = "suggestion_dismissed"
    source_kind: SourceKind
    source_ref: str
    marker: str


class AlreadyDismissed(StepResult):
    outcome: Literal["already_dismissed"] = "already_dismissed"
    source_kind: SourceKind
    source_ref: str
    marker: str


DismissResult = Annotated[SuggestionDismissed | AlreadyDismissed, Field(discriminator="outcome")]


def suggest_defects(session: Session, *, settings: Settings, now: datetime | None = None) -> SuggestionsResult:
    """Read only. Oldest feed code first, then the kind of suggestion and its rule."""
    now = now or datetime.now(UTC)
    feeds_repo = FeedRepository(session)
    feeds = [*feeds_repo.list("registered"), *feeds_repo.list("paused")]
    ids = [f.id for f in feeds]
    code = {f.id: f.code for f in feeds}
    found: list[Suggestion] = []

    for g in referred_groups(session, feed_ids=ids):
        found.append(Suggestion(
            source_kind="provider_referral", source_ref=f"{g.feed_id}|{g.rule_key}|{g.pattern}", marker="", feed_id=g.feed_id,
            feed_code=g.feed_code, rule_key=g.rule_key, title=f"{g.feed_code} sent {g.rule_key} values the provider must correct",
            reason=f"Referred to the provider by {g.decided_by}: {g.reason}"))
    for p in find_patterns(session, feed_ids=ids, as_of=now, window_days=settings.pattern_window_days,
                           min_loads=settings.pattern_min_loads):
        found.append(Suggestion(
            source_kind="recurring_pattern", source_ref=f"{p.feed_id}|{p.rule_key}|{p.dimension}|{p.value}", marker="",
            feed_id=p.feed_id, feed_code=p.feed_code, rule_key=p.rule_key,
            title=f"{p.rule_key} keeps failing in {p.feed_code} ({p.dimension.replace('_', ' ')} {p.value})",
            reason=f"It failed in {p.failing_loads} of {p.loads_in_window} loads with the same {p.dimension.replace('_', ' ')} "
                   f"({p.value}) in the last {settings.pattern_window_days} days."))
    for feed in feeds:
        missed = missed_deliveries(session, feed.id, now)
        if len(missed) >= MISSED_MIN:
            found.append(Suggestion(
                source_kind="delivery", source_ref=f"{feed.id}|missed", marker=missed[-1].due_at.astimezone(UTC).isoformat(),
                feed_id=feed.id, feed_code=feed.code, rule_key=None, title=f"{feed.code} missed {len(missed)} deliveries this week",
                reason=f"{len(missed)} expected deliveries did not come in the last {MISSED_DAYS} days; the newest was due "
                       f"{missed[-1].due_at.astimezone(UTC):%Y-%m-%d %H:%M} UTC."))
        for rule, run in rule_failure_runs(session, feed.id, as_of=now, window_days=settings.pattern_window_days).items():
            if len(run) >= RULE_FAILURE_RUN:
                found.append(Suggestion(
                    source_kind="rule_failure", source_ref=f"{feed.id}|{rule}", marker=str(run[0].load_id), feed_id=feed.id,
                    feed_code=feed.code, rule_key=rule, title=f"{rule} fails in {code[feed.id]}, {len(run)} loads in a row",
                    reason=f"{rule} still flags rows in the newest {len(run)} loads in a row, from {run[-1].received_on} "
                           f"to {run[0].received_on}."))

    repo = DefectRepository(session)
    open_sources = {(d.source_kind, d.source_ref) for d in repo.list_all() if d.status in OPEN_STATUSES}
    dismissed = repo.dismissed_markers()
    shown = [s for s in found if (s.source_kind, s.source_ref) not in open_sources
             and (s.source_kind, s.source_ref, s.marker) not in dismissed]
    if not shown:
        return NoSuggestions()
    return SuggestionsFound(suggestions=sorted(shown, key=lambda s: (s.feed_code, s.source_kind, s.rule_key or "", s.source_ref)))


def dismiss_suggestion(session: Session, *, user: User, source_kind: str, source_ref: str, marker: str,
                       note: str | None) -> DismissResult:
    """One row per source and marker, whoever dismisses it. A source ref that is blank is refused (422)."""
    if not source_ref.strip():
        raise DefectTextRefused("A dismissal names the source it is about")
    repo = DefectRepository(session)
    repo.lock_source(source_kind, source_ref)
    if marker in repo.dismissed(source_kind, source_ref):
        return AlreadyDismissed(source_kind=source_kind, source_ref=source_ref, marker=marker)
    repo.dismiss(source_kind=source_kind, source_ref=source_ref, marker=marker, dismissed_by=user.id,
                 note=(note or "").strip() or None)
    return SuggestionDismissed(source_kind=source_kind, source_ref=source_ref, marker=marker)
