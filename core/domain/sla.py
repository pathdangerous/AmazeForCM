"""A feed's SLA by event, with escalation levels (phase 7.31; migration 0047). A person's setting, never a proposal.

SlaInput is what a person enters: for each event (late, failed, running_long) up to 4 levels, each with the minutes after the
breach (level 1 at 0, then strictly more) and one or more backend users. An event with no levels is off. Its validator says
what the database checks too, so a refusal is named before anything is written. SlaConfig is a stored version.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

SlaEvent = Literal["late", "failed", "running_long"]
EVENTS: tuple[SlaEvent, ...] = ("late", "failed", "running_long")
MAX_LEVELS = 4
UserId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def event_words(event: str) -> str:
    return event.replace("_", " ")


class SlaLevel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, from_attributes=True)

    level: Annotated[int, Field(ge=1)]
    minutes: Annotated[int, Field(ge=0, le=10080)]  # at most a week after the breach
    recipients: list[UserId] = []  # backend users, told in-app
    contacts: list[UUID] = []  # phase 7.31b: contacts (contact_id); in-app through their user, else recorded external_pending


Side = Literal["receiver", "sender"]
SIDES: tuple[Side, ...] = ("receiver", "sender")


class SideLevels(BaseModel):
    """Phase 7.31b: the provider's (sender) ladder of each event. Optional: empty is off."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    late: list[SlaLevel] = []
    failed: list[SlaLevel] = []
    running_long: list[SlaLevel] = []


def _check_ladder(levels: list[SlaLevel], words: str) -> None:
    if len(levels) > MAX_LEVELS:
        raise ValueError(f"{words}: at most {MAX_LEVELS} levels")
    if [lv.level for lv in levels] != list(range(1, len(levels) + 1)):
        raise ValueError(f"{words}: the levels must be numbered 1, 2, ... with no gap")
    for lv in levels:
        if not lv.recipients and not lv.contacts:
            raise ValueError(f"{words} level {lv.level}: at least one recipient (a person or a contact)")
        if len(set(lv.recipients)) != len(lv.recipients) or len(set(lv.contacts)) != len(lv.contacts):
            raise ValueError(f"{words} level {lv.level}: a recipient is named twice")
    if levels and levels[0].minutes != 0:
        raise ValueError(f"{words}: level 1 is at 0 minutes")
    for before, after in zip(levels, levels[1:]):
        if after.minutes <= before.minutes:
            raise ValueError(f"{words} level {after.level}: more minutes than level {before.level}")


class SlaInput(BaseModel):
    """The receiver side (us) is the 7.31 shape (late, failed, running_long); `sender` is the provider's side (7.31b). A 7.31
    body is still valid and means receiver-only."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    late: list[SlaLevel] = []
    failed: list[SlaLevel] = []
    running_long: list[SlaLevel] = []
    sender: SideLevels = SideLevels()
    running_long_minutes: Annotated[int, Field(ge=1, le=1440)] | None = None  # N: a load still received N minutes after
    note: Annotated[str, StringConstraints(max_length=500)] | None = None

    @model_validator(mode="after")
    def _ladders_fit(self) -> SlaInput:
        for side in SIDES:
            for event in EVENTS:
                _check_ladder(self.levels(event, side), event_words(event) + (" (sender side)" if side == "sender" else ""))
        if (self.running_long or self.sender.running_long) and self.running_long_minutes is None:
            raise ValueError("running long: say after how many minutes a load is running long")
        return self

    def levels(self, event: str, side: str = "receiver") -> list[SlaLevel]:
        return list(getattr(self if side == "receiver" else self.sender, event))

    def events_on(self) -> list[SlaEvent]:
        return [e for e in EVENTS if any(self.levels(e, side) for side in SIDES)]

    def recipients(self) -> set[str]:
        return {r for side in SIDES for e in EVENTS for lv in self.levels(e, side) for r in lv.recipients}

    def contact_ids(self) -> set[UUID]:
        return {c for side in SIDES for e in EVENTS for lv in self.levels(e, side) for c in lv.contacts}


class SlaConfig(SlaInput):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: UUID
    feed_id: UUID
    version: int
    created_at: datetime
    decided_by: str
