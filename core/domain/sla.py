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
    recipients: list[UserId]


class SlaInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    late: list[SlaLevel] = []
    failed: list[SlaLevel] = []
    running_long: list[SlaLevel] = []
    running_long_minutes: Annotated[int, Field(ge=1, le=1440)] | None = None  # N: a load still received N minutes after
    note: Annotated[str, StringConstraints(max_length=500)] | None = None

    @model_validator(mode="after")
    def _ladders_fit(self) -> SlaInput:
        for event in EVENTS:
            levels = self.levels(event)
            words = event_words(event)
            if len(levels) > MAX_LEVELS:
                raise ValueError(f"{words}: at most {MAX_LEVELS} levels")
            if [lv.level for lv in levels] != list(range(1, len(levels) + 1)):
                raise ValueError(f"{words}: the levels must be numbered 1, 2, ... with no gap")
            for lv in levels:
                if not lv.recipients:
                    raise ValueError(f"{words} level {lv.level}: at least one recipient")
                if len(set(lv.recipients)) != len(lv.recipients):
                    raise ValueError(f"{words} level {lv.level}: a recipient is named twice")
            if levels and levels[0].minutes != 0:
                raise ValueError(f"{words}: level 1 is at 0 minutes")
            for before, after in zip(levels, levels[1:]):
                if after.minutes <= before.minutes:
                    raise ValueError(f"{words} level {after.level}: more minutes than level {before.level}")
        if self.running_long and self.running_long_minutes is None:
            raise ValueError("running long: say after how many minutes a load is running long")
        return self

    def levels(self, event: str) -> list[SlaLevel]:
        return list(getattr(self, event))

    def events_on(self) -> list[SlaEvent]:
        return [e for e in EVENTS if self.levels(e)]

    def recipients(self) -> set[str]:
        return {r for e in EVENTS for lv in self.levels(e) for r in lv.recipients}


class SlaConfig(SlaInput):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: UUID
    feed_id: UUID
    version: int
    created_at: datetime
    decided_by: str
