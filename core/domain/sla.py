"""A feed's SLA by event, with escalation levels (phase 7.31; migration 0047). A person's setting, never a proposal.

Phase 7.39 (migration 0059; plan docs/plans/phase-7.39.md): events come from a catalogue and ladders reach teams.
SlaTableInput is what a person enters now: the events picked (not success), each with its SLA minutes (running_long only) and
a ladder of rows: level, after (minutes after the breach), side, team, channels, impact (required from level 2). Its validator
says what the database checks too, so a refusal is named before anything is written. SlaConfig is a stored version, always in
the new shape (the migration converted every older one).

SlaInput is the 7.31 / 7.31b body (late, failed, running_long; users and contacts). The API still accepts it: it is stored as
7.31 rows and converted on the same version by the database's own function (plan, assumption 11).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

SlaEvent = Literal["late", "failed", "running_long"]
EVENTS: tuple[SlaEvent, ...] = ("late", "failed", "running_long")
MAX_LEVELS = 4
UserId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def event_words(event: str) -> str:
    return event.replace("_", " ")


def notice_line(event: str, level: int, side: str, teams: list[tuple[str, str | None, str | None]]) -> str:
    """Phase 7.39, assumption 13: what a level means, in the notice and on Monitoring. `teams`: (name, on-call number, impact)
    of each team of the level, first by name."""
    impact = "; ".join(dict.fromkeys(i.strip() for _n, _o, i in teams if i)) or "not stated"
    named = "; ".join(f"{n}, on call: {o or 'not set'}" for n, o, _i in teams) or "none"
    provider = " (provider side)" if side == "sender" else ""
    return (f"{EVENT_NAMES.get(event, event_words(event))}, level {level}{provider}. "
            f"Impact: {impact}{'' if impact.endswith(('.', '!', '?')) else '.'} Team: {named}.")


# ---- phase 7.39: the catalogue (seeded by migration 0059 in sla_event_types, in this order)
CatalogueEvent = Literal["waiting_for_file", "upstream_delayed", "running_long", "wrong_format", "empty_file",
                         "exceptions_over_tolerance", "load_failed", "success"]
CATALOGUE: tuple[CatalogueEvent, ...] = ("waiting_for_file", "upstream_delayed", "running_long", "wrong_format", "empty_file",
                                         "exceptions_over_tolerance", "load_failed", "success")
CONFIGURABLE = CATALOGUE[:-1]  # success is logged only: never configured, never a breach
EVENT_NAMES = {"waiting_for_file": "Waiting for file", "upstream_delayed": "Upstream delayed", "running_long": "Running long",
               "wrong_format": "Wrong format", "empty_file": "Empty file",
               "exceptions_over_tolerance": "Exceptions over tolerance", "load_failed": "Load failed", "success": "Success",
               "late": "Late", "failed": "Failed"}  # the last two: breaches opened before 0059
DUE_EVENTS = ("late", "waiting_for_file", "upstream_delayed")  # a breach of a due instant (no load)
OUTCOME_EVENTS = ("failed", "wrong_format", "empty_file", "exceptions_over_tolerance", "load_failed")  # a finished load
LADDER_OF = {"late": "waiting_for_file", "failed": "load_failed"}  # an old breach escalates on its converted ladder
Channel = Literal["in_app", "email", "sms"]
CHANNELS: tuple[Channel, ...] = ("in_app", "email", "sms")
Impact = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
BreachEvent = Literal["late", "failed", "waiting_for_file", "upstream_delayed", "running_long", "wrong_format", "empty_file",
                      "exceptions_over_tolerance", "load_failed"]


class LadderStep(BaseModel):
    """One row of the SLA table: one team at one level of one side of an event."""

    model_config = ConfigDict(extra="forbid", frozen=True, from_attributes=True)

    level: Annotated[int, Field(ge=1, le=4)]
    after: Annotated[int, Field(ge=0, le=10080)]  # minutes after the breach; at most a week
    side: Literal["receiver", "sender"] = "receiver"
    team_id: UUID
    channels: list[Channel] = ["in_app"]
    impact: Impact | None = None

    @field_validator("impact", mode="before")
    @classmethod
    def _blank_is_none(cls, value):
        return None if isinstance(value, str) and not value.strip() else value


class EventSla(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    event: Literal["waiting_for_file", "upstream_delayed", "running_long", "wrong_format", "empty_file",
                   "exceptions_over_tolerance", "load_failed"]
    sla_minutes: Annotated[int, Field(ge=1, le=1440)] | None = None  # running_long only
    ladder: list[LadderStep] = []

    def levels(self, side: str) -> list[tuple[int, int, list[LadderStep]]]:
        """(level, after, rows) of one side, level 1 first."""
        rows = [r for r in self.ladder if r.side == side]
        return [(n, next(r.after for r in rows if r.level == n), [r for r in rows if r.level == n])
                for n in sorted({r.level for r in rows})]


def _check_event(e: EventSla) -> None:
    name = EVENT_NAMES[e.event]
    if e.event == "running_long" and e.sla_minutes is None:
        raise ValueError(f"{name}: say after how many minutes a load is running long (the SLA)")
    if e.event != "running_long" and e.sla_minutes is not None:
        raise ValueError(f"{name}: has no SLA minutes of its own")
    if not e.ladder:
        raise ValueError(f"{name}: add level 1 (a team to tell)")
    for side in SIDES:
        words = name + (" (provider side)" if side == "sender" else "")
        levels = e.levels(side)
        if len(levels) > MAX_LEVELS:
            raise ValueError(f"{words}: at most {MAX_LEVELS} levels")
        if [n for n, _a, _r in levels] != list(range(1, len(levels) + 1)):
            raise ValueError(f"{words}: the levels must be numbered 1, 2, ... with no gap")
        for n, after, rows in levels:
            if any(r.after != after for r in rows):
                raise ValueError(f"{words} level {n}: every row of a level has the same After")
            teams = [r.team_id for r in rows]
            if len(set(teams)) != len(teams):
                raise ValueError(f"{words} level {n}: a team is named twice")
            for r in rows:
                if not r.channels or len(set(r.channels)) != len(r.channels):
                    raise ValueError(f"{words} level {n}: pick each channel once, at least one")
                if n > 1 and r.impact is None:
                    raise ValueError(f"{words} level {n}: say the business impact (required from level 2)")
        if levels and levels[0][1] != 0:
            raise ValueError(f"{words}: level 1 is at 0 minutes")
        for (n0, a0, _r0), (n1, a1, _r1) in zip(levels, levels[1:]):
            if a1 <= a0:
                raise ValueError(f"{words} level {n1}: more minutes than level {n0}")


class SlaTableInput(BaseModel):
    """Phase 7.39: the SLA table of a feed. An event not listed is off."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    events: list[EventSla]
    note: Annotated[str, StringConstraints(max_length=500)] | None = None

    @model_validator(mode="after")
    def _table_fits(self) -> SlaTableInput:
        codes = [e.event for e in self.events]
        if len(set(codes)) != len(codes):
            raise ValueError("an event is configured twice")
        for e in self.events:
            _check_event(e)
        return self

    def event(self, code: str) -> EventSla | None:
        return next((e for e in self.events if e.event == code), None)

    def events_on(self) -> list[str]:
        return [e for e in CONFIGURABLE if self.event(e) is not None]

    def team_ids(self) -> set[UUID]:
        return {r.team_id for e in self.events for r in e.ladder}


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


class SlaConfig(SlaTableInput):
    """A stored version, in the 7.39 shape (sla_config_events and sla_ladder_steps)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: UUID
    feed_id: UUID
    version: int
    created_at: datetime
    decided_by: str

    def ladder_for(self, breach_event: str) -> EventSla | None:
        """The ladder a breach escalates on: an old `late` on waiting_for_file, an old `failed` on load_failed."""
        return self.event(LADDER_OF.get(breach_event, breach_event))
