"""Setting and showing a feed's SLA (phase 7.31, T1 and T4; plan docs/plans/phase-7.31.md, assumptions 1 to 6, 21).

An SLA is a person's setting, not an agent's proposal: there is no model call. A change is a new version with all its levels
(rule 7); the person and the moment are kept. The feed row is locked first. The step flushes; the caller commits.

set_sla(...)      sla_saved; InvalidSla (422) for a recipient who is not a backend user, or late on a one-time feed.
                  Phase 7.39: the SLA table (events on teams): InvalidSla for an unknown team, email on a team with no group
                  email, sms on a team with no on-call number, or waiting_for_file / upstream_delayed on a one-time feed. A 7.31
                  body is still taken and converted by the database's own function (plan, assumption 11).
sla_of(...)       sla_shown (the version in force, every version, the breaches of the last 30 days, counts per event, the
                  teams and the event catalogue, the schedule's wait period) or sla_not_set. `arrived_not_loaded` is set by the
                  API after the drop folder is listed with no connection held.
open_breaches(...) the breaches of some feeds open at a moment, with the highest level sent (Monitoring, phase 7.31 T4).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.domain.contacts import Contact
from core.domain.sla import CONFIGURABLE, BreachEvent, SlaConfig, SlaInput, SlaTableInput, event_words, notice_line
from core.domain.teams import Team
from core.repositories.contacts import ContactRepository
from core.repositories.feeds import FeedRepository
from core.repositories.schedules import FeedScheduleRepository
from core.repositories.sla import SlaRepository
from core.repositories.tables import (BreachClosureRow, EscalationSendRow, EscalationTeamSendRow, MessageSendRow,
                                     SlaBreachRow)
from core.repositories.teams import TeamRepository
from core.steps.errors import StepInputError
from core.steps.result import StepResult
from ports.identity.base import User

SHOWN_DAYS = 30


class InvalidSla(StepInputError):
    """A ladder the input cannot refuse by itself: a recipient who is not a backend user, or a late event on a one-time feed."""


class SlaSaved(StepResult):
    outcome: Literal["sla_saved"] = "sla_saved"
    sla: SlaConfig


class ContactSend(BaseModel):
    """Phase 7.31b: what a contact on a sent level got: in-app (through its user) or recorded external_pending (its email)."""

    model_config = ConfigDict(frozen=True)

    contact_id: UUID
    name: str
    channel: Literal["inapp", "external_pending"]
    email: str | None
    user_id: str | None


class TeamSend(BaseModel):
    """Phase 7.39: what one team got on one channel: in-app sent (to `users`), email or sms recorded not_sent (`address`)."""

    model_config = ConfigDict(frozen=True)

    team_id: UUID
    team_version: int
    name: str
    on_call: str | None
    channel: Literal["in_app", "email", "sms"]
    status: Literal["sent", "not_sent"]
    address: str | None
    impact: str | None
    users: list[str]


class Send(BaseModel):
    model_config = ConfigDict(frozen=True)

    level: int
    recipients: list[str]
    sent_at: datetime
    side: Literal["receiver", "sender"] = "receiver"  # phase 7.31b
    contacts: list[ContactSend] = []
    teams: list[TeamSend] = []  # phase 7.39


class Breach(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    feed_id: UUID
    event: BreachEvent  # phase 7.39: the catalogue's codes, and 7.31's late and failed for breaches opened before 0059
    due_at: datetime | None
    load_id: UUID | None
    breached_at: datetime
    opened_at: datetime
    detail: str
    closed_at: datetime | None
    closed_reason: str | None
    sends: list[Send]

    @computed_field  # the API returns it: the SLA panel's breaches list shows the same words
    @property
    def line(self) -> str:
        """Phase 7.39, assumption 14: Monitoring's reason. "SLA " + the notice line of the highest receiver-side level sent
        (else the highest sender-side one); a breach with no team send there keeps 7.31's words."""
        ours = [s for s in self.sends if s.side == "receiver"] or list(self.sends)
        top = max(ours, key=lambda s: s.level, default=None)
        if top is None or not top.teams:
            return f"SLA {event_words(self.event)} open at level {self.level}"
        teams = {t.team_id: t for t in top.teams}  # a team is one row per channel: once each, as sent
        return "SLA " + notice_line(self.event, top.level, top.side, sorted(
            ((t.name, t.on_call, t.impact) for t in teams.values()), key=lambda x: x[0].lower()))

    @property
    def level(self) -> int:
        """The highest receiver-side level sent (7.31's meaning); a breach with only sender sends gives its highest of those."""
        ours = [s.level for s in self.sends if s.side == "receiver"]
        return max(ours or [s.level for s in self.sends], default=0)


class EventType(BaseModel):
    """Phase 7.39: one row of the catalogue (sla_event_types)."""

    model_config = ConfigDict(frozen=True, from_attributes=True)

    code: str
    name: str
    description: str
    fires_when: str
    sla_kind: Literal["minutes", "wait_period", "at_outcome", "none"]
    notifies: bool


class SlaShown(StepResult):
    outcome: Literal["sla_shown"] = "sla_shown"
    feed_id: UUID
    current: SlaConfig
    versions: list[SlaConfig]
    breaches: list[Breach]  # opened in the last 30 days, newest first
    counts: dict[str, int]  # per event, over the same breaches
    arrived_not_loaded: bool = False  # a drop-folder file newer than the last fetch: arrived, not loaded
    backend_users: list[str] = []  # who a level may name (set by the API from the Identity port)
    contacts: list[Contact] = []  # phase 7.31b: the contacts a level may name (their latest versions)
    teams: list[Team] = []  # phase 7.39: the teams a ladder row may name (their latest versions)
    catalogue: list[EventType] = []  # phase 7.39: the events, in order
    wait_minutes: int | None = None  # the schedule's wait period: the SLA of waiting_for_file and upstream_delayed


class SlaNotSet(StepResult):
    outcome: Literal["sla_not_set"] = "sla_not_set"
    feed_id: UUID
    arrived_not_loaded: bool = False
    backend_users: list[str] = []
    contacts: list[Contact] = []
    teams: list[Team] = []
    catalogue: list[EventType] = []
    wait_minutes: int | None = None


SlaResult = Annotated[SlaShown | SlaNotSet, Field(discriminator="outcome")]


def set_sla(session: Session, *, feed_id: UUID, sla: SlaTableInput | SlaInput, user: User, known_users: Iterable[str],
            names: Mapping[str, str] | None = None) -> SlaSaved:
    """FeedNotFound for an unknown feed. `known_users`: the backend users (every role but requester); `names`: their display
    names, for the one-member teams a 7.31 body converts to. The caller's role is checked by the API (backend team or
    exception manager)."""
    FeedRepository(session).lock(feed_id)
    schedule = FeedScheduleRepository(session).current(feed_id)
    one_time = schedule is not None and schedule.kind == "one_time"
    if isinstance(sla, SlaTableInput):
        _check_table(session, sla, one_time=one_time)
    else:
        _check_legacy(session, sla, known_users=known_users, one_time=one_time)
    return SlaSaved(sla=SlaRepository(session).add_version(feed_id=feed_id, sla=sla, decided_by=user.id, names=names))


def _check_table(session: Session, sla: SlaTableInput, *, one_time: bool) -> None:
    """What the input cannot check by itself (phase 7.39, assumption 6): the teams exist and can take each channel."""
    teams = TeamRepository(session).current_of(sla.team_ids())
    missing = sorted(str(t) for t in sla.team_ids() - set(teams))
    if missing:
        raise InvalidSla(f"Not a team: {', '.join(missing)}")
    for e in sla.events:
        for r in e.ladder:
            t = teams[r.team_id]
            if "email" in r.channels and t.group_email is None:
                raise InvalidSla(f"{t.name} has no group email: pick in-app or SMS, or add the email on the Teams page")
            if "sms" in r.channels and t.on_call is None:
                raise InvalidSla(f"{t.name} has no on-call number: pick in-app or email, or add the number on the Teams page")
    if one_time and {"waiting_for_file", "upstream_delayed"} & set(sla.events_on()):
        raise InvalidSla("A one-time feed has no waiting for file or upstream delayed event: it expects no deliveries")


def _check_legacy(session: Session, sla: SlaInput, *, known_users: Iterable[str], one_time: bool) -> None:
    unknown = sorted(sla.recipients() - set(known_users))
    if unknown:
        raise InvalidSla(f"Not a backend user: {', '.join(unknown)}")
    missing = sorted(str(c) for c in sla.contact_ids() - set(ContactRepository(session).current_of(sla.contact_ids())))
    if missing:  # phase 7.31b: the database refuses it too
        raise InvalidSla(f"Not a contact: {', '.join(missing)}")
    if (sla.late or sla.sender.late) and one_time:
        raise InvalidSla("A one-time feed has no late event: it expects no deliveries")


def sla_of(session: Session, feed_id: UUID, *, now: datetime | None = None) -> SlaShown | SlaNotSet:
    """Read only. FeedNotFound for an unknown feed."""
    now = now or datetime.now(UTC)
    FeedRepository(session).get(feed_id)
    configs = SlaRepository(session)
    versions = configs.list_for_feed(feed_id)
    schedule = FeedScheduleRepository(session).current(feed_id)
    extra = {"contacts": ContactRepository(session).list_current(), "teams": TeamRepository(session).list_current(),
             "catalogue": [EventType.model_validate(r) for r in configs.catalogue()],
             "wait_minutes": schedule.grace_minutes if schedule is not None and schedule.kind == "recurring" else None}
    if not versions:
        return SlaNotSet(feed_id=feed_id, **extra)
    shown = breaches(session, [feed_id], since=now - timedelta(days=SHOWN_DAYS))
    counts = {e: sum(b.event == e for b in shown) for e in CONFIGURABLE}
    for b in shown:  # breaches opened before 0059 keep their code
        counts.setdefault(b.event, sum(x.event == b.event for x in shown))
    return SlaShown(feed_id=feed_id, current=versions[-1], versions=versions, breaches=shown, counts=counts, **extra)


def breaches(session: Session, feed_ids: Sequence[UUID], *, since: datetime | None = None,
             until: datetime | None = None) -> list[Breach]:
    """The breaches of the feeds opened in [since, until], newest first, each with its closure and sends."""
    query = select(SlaBreachRow).where(SlaBreachRow.feed_id.in_(list(feed_ids)))
    if since is not None:
        query = query.where(SlaBreachRow.opened_at >= since)
    if until is not None:
        query = query.where(SlaBreachRow.opened_at <= until)
    rows = session.scalars(query.order_by(SlaBreachRow.opened_at.desc(), SlaBreachRow.id)).all()
    ids = [r.id for r in rows]
    closures = {c.breach_id: c for c in session.scalars(select(BreachClosureRow).where(BreachClosureRow.breach_id.in_(ids)))}
    sends: dict[UUID, list[Send]] = {}
    rows_sent = session.scalars(select(EscalationSendRow).where(EscalationSendRow.breach_id.in_(ids))
                                .order_by(EscalationSendRow.side, EscalationSendRow.level)).all()
    told: dict[UUID, list[MessageSendRow]] = {}  # phase 7.31b: each contact's message, per send
    for m in session.scalars(select(MessageSendRow).where(MessageSendRow.escalation_send_id.in_([s.id for s in rows_sent]))):
        told.setdefault(m.escalation_send_id, []).append(m)
    names = ContactRepository(session).current_of(m.contact_id for found in told.values() for m in found)
    by_team: dict[UUID, list[TeamSend]] = {}  # phase 7.39: what each team got, with the team version it was sent to
    team_rows = session.scalars(select(EscalationTeamSendRow).where(
        EscalationTeamSendRow.escalation_send_id.in_([s.id for s in rows_sent]))
        .order_by(EscalationTeamSendRow.created_at, EscalationTeamSendRow.id)).all()
    teams = TeamRepository(session)
    versions = {(t.team_id, t.team_version): teams.version(t.team_id, t.team_version)
                for t in team_rows}
    for t in team_rows:
        v = versions[(t.team_id, t.team_version)]
        by_team.setdefault(t.escalation_send_id, []).append(TeamSend(
            team_id=t.team_id, team_version=t.team_version, name=v.name if v else "?", on_call=v.on_call if v else None,
            channel=t.channel, status=t.status, address=t.address, impact=t.impact, users=list(t.users)))
    for s in rows_sent:
        contacts = [ContactSend(contact_id=m.contact_id, name=names[m.contact_id].name if m.contact_id in names else "?",
                                channel=m.channel, email=m.email, user_id=m.user_id)
                    for m in sorted(told.get(s.id, []), key=lambda m: str(m.contact_id))]
        sends.setdefault(s.breach_id, []).append(Send(level=s.level, recipients=list(s.recipients), sent_at=s.sent_at,
                                                      side=s.side, contacts=contacts, teams=by_team.get(s.id, [])))
    return [Breach(id=r.id, feed_id=r.feed_id, event=r.event, due_at=r.due_at, load_id=r.load_id, breached_at=r.breached_at,
                   opened_at=r.opened_at, detail=r.detail,
                   closed_at=closures[r.id].closed_at if r.id in closures else None,
                   closed_reason=closures[r.id].reason if r.id in closures else None, sends=sends.get(r.id, []))
            for r in rows]


def open_breaches(session: Session, feed_ids: Sequence[UUID], *, as_of: datetime) -> list[Breach]:
    """The breaches opened by `as_of` and not closed by then; each one's `level` counts only the sends made by then."""
    found = []
    for b in breaches(session, feed_ids, until=as_of):
        if b.closed_at is not None and b.closed_at <= as_of:
            continue
        found.append(b.model_copy(update={"sends": [s for s in b.sends if s.sent_at <= as_of]}))
    return found
