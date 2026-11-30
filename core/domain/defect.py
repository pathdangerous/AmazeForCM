"""The defect repository (phase 7.25; plan docs/plans/phase-7.25.md, assumptions 1 to 7): the kinds, statuses and moves that
defects, defect_events and defect_dismissals (migration 0042) share with the steps. Migration 0042 writes the same lists out in
full; a test keeps them equal."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, get_args
from uuid import UUID

from pydantic import BaseModel, ConfigDict

SourceKind = Literal["exception_group", "drift_finding", "held_load", "failed_load", "pipeline_run", "delivery",
                     "provider_referral", "recurring_pattern", "rule_failure", "manual"]
SOURCE_KINDS: tuple[str, ...] = get_args(SourceKind)

DefectSeverity = Literal["critical", "high", "medium", "low"]
DEFECT_SEVERITIES: tuple[str, ...] = get_args(DefectSeverity)

DefectStatus = Literal["open", "assigned", "in_progress", "fixed", "verified", "closed", "rejected", "duplicate", "wont_fix"]
STATUSES: tuple[str, ...] = get_args(DefectStatus)
OPEN_STATUSES: tuple[str, ...] = ("open", "assigned", "in_progress", "fixed", "verified")
TERMINAL_STATUSES: tuple[str, ...] = ("closed", "rejected", "duplicate", "wont_fix")
REOPENABLE: tuple[str, ...] = ("fixed", "verified", "closed")
ENDINGS: tuple[str, ...] = ("rejected", "duplicate", "wont_fix")  # from any open state
NEXT_STEP: dict[str, str] = {"open": "assigned", "assigned": "in_progress", "in_progress": "fixed", "fixed": "verified",
                             "verified": "closed"}
MOVES: tuple[str, ...] = tuple(s for s in STATUSES if s != "open")  # what a `status` event may move to

EventKind = Literal["raised", "assigned", "status", "comment", "severity", "linked", "reopened"]
EVENTS: tuple[str, ...] = get_args(EventKind)


def allowed_moves(status: str) -> list[str]:
    """The statuses a `status` event may move a defect in `status` to (assumption 6)."""
    if status not in OPEN_STATUSES:
        return []
    return [NEXT_STEP[status], *ENDINGS]


class Defect(BaseModel):
    """One defect with its current state (the view defect_current)."""

    model_config = ConfigDict(from_attributes=True, frozen=True)

    id: UUID
    number: str
    title: str
    source_kind: SourceKind
    source_ref: str
    feed_id: UUID | None
    feed_code: str | None
    product_id: UUID | None
    product_code: str | None
    rule_key: str | None
    element_key: str | None
    owner: str
    created_by: str
    created_at: datetime
    status: DefectStatus
    assignee: str | None
    severity: DefectSeverity
    updated_at: datetime
    closed_at: datetime | None


class DefectEvent(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)

    id: UUID
    seq: int
    defect_id: UUID
    event: EventKind
    from_value: str | None
    to_value: str | None
    actor: str
    note: str | None
    related_defect_id: UUID | None
    detail: dict[str, Any]
    created_at: datetime
