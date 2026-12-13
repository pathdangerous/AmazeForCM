"""A load's run timeline (phase 7.40, T1; plan docs/plans/phase-7.40.md, assumptions 1 to 9). Read only; no model call.

timeline_of(session, load_id)   timeline_shown: the load's events oldest first, each with its time, words and detail, built
                                from what is recorded (A3); `not_recorded` names what a load from before this phase could
                                not record (A6). LoadNotFound for an unknown load.

Events, in the order kept for equal times (A5): file_arrived, arrival_checked, load_started, stage_started / stage_ended
(per stage), certified, mastered, dependent_told, then each SLA breach of the load (A4): breach_opened, level_sent,
breach_closed.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import or_, select, tuple_
from sqlalchemy.orm import Session

from core.domain.sla import EVENT_NAMES
from core.repositories.feeds import FeedRepository
from core.repositories.loads import LoadRepository
from core.repositories.run_events import RunEventRepository
from core.repositories.tables import (BreachClosureRow, EscalationSendRow, EscalationTeamSendRow, LoadCertificationRow,
                                      LoadRow, LoadStageRow, MasteringRunRow, SlaBreachRow, TeamRow)
from core.steps.result import StepResult

TimelineEvent = Literal["file_arrived", "arrival_checked", "load_started", "stage_started", "stage_ended", "certified",
                        "mastered", "dependent_told", "breach_opened", "level_sent", "breach_closed"]
STAGE_ORDER = ("raw", "curated", "validated", "standard")
NOT_RECORDED_NOTE = "Not recorded before phase 7.40"


class RunEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    event: TimelineEvent
    at: datetime
    words: str
    detail: dict[str, Any] = {}


class TimelineShown(StepResult):
    outcome: Literal["timeline_shown"] = "timeline_shown"
    load_id: UUID
    feed_id: UUID
    feed_code: str
    purpose: str
    status: str
    events: list[RunEvent]
    not_recorded: list[str]  # A6: what a load from before this phase could not record
    note: str | None


def _say(word: str) -> str:
    return word.replace("_", " ")


def _when(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def timeline_of(session: Session, load_id: UUID) -> TimelineShown:
    load = LoadRepository(session).get(load_id)  # LoadNotFound
    row = session.get(LoadRow, load_id)
    feed = FeedRepository(session).get(load.feed_id)
    events: list[RunEvent] = [RunEvent(event="file_arrived", at=row.received_at, words="File arrived.",
                                       detail={"file_ref": row.file_ref})]
    recorded = RunEventRepository(session).for_load(load_id)
    checked = next((e for e in recorded if e.event == "arrival_checked"), None)
    not_recorded: list[str] = []
    if checked is not None:
        events.append(RunEvent(event="arrival_checked", at=checked.at, detail=dict(checked.detail),
                               words=f"Arrival checked: {_say(checked.detail.get('outcome', ''))}."))
    elif row.arrival_outcome is not None and row.finished_at is not None and row.status in ("quarantined", "held") \
            and not session.scalars(select(LoadStageRow.id).where(LoadStageRow.load_id == load_id).limit(1)).first():
        # an old load that ended on arrival: its finish time is the check's, the same write (A3)
        events.append(RunEvent(event="arrival_checked", at=row.finished_at, detail={"outcome": row.arrival_outcome},
                               words=f"Arrival checked: {_say(row.arrival_outcome)}."))
    elif row.arrival_outcome is not None:
        not_recorded.append("arrival checked")

    stages = sorted(session.scalars(select(LoadStageRow).where(LoadStageRow.load_id == load_id)),
                    key=lambda s: (s.started_at, STAGE_ORDER.index(s.stage) if s.stage in STAGE_ORDER else 9))
    if stages:
        events.append(RunEvent(event="load_started", at=stages[0].started_at, words="Load started."))
    for s in stages:
        events.append(RunEvent(event="stage_started", at=s.started_at, words=f"Stage {s.stage} started.",
                               detail={"stage": s.stage}))
        done = (f"{s.rows_in} rows in, {s.rows_out} out" if s.outcome == "stage_completed" else "failed")
        events.append(RunEvent(event="stage_ended", at=s.finished_at, words=f"Stage {s.stage} ended: {done}.",
                               detail={"stage": s.stage, "outcome": s.outcome, "rows_in": s.rows_in, "rows_out": s.rows_out}))

    cert = session.scalars(select(LoadCertificationRow).where(LoadCertificationRow.load_id == load_id)).first()
    if cert is not None:
        verdict = "released" if cert.outcome == "released" else "held"
        events.append(RunEvent(
            event="certified", at=cert.created_at,
            words=f"Certified: {verdict}, trust {float(cert.trust_score):.1f} (threshold {float(cert.threshold):.1f}).",
            detail={"outcome": cert.outcome, "trust_score": float(cert.trust_score), "threshold": float(cert.threshold),
                    "rows": cert.rows, "flagged_rows": cert.flagged_rows}))
    for m in session.scalars(select(MasteringRunRow).where(MasteringRunRow.load_id == load_id)
                             .order_by(MasteringRunRow.created_at)):
        events.append(RunEvent(
            event="mastered", at=m.created_at,
            words=(f"Mastered: {_say(m.outcome)}, {m.securities} securities ({m.new_securities} new)." if m.error is None
                   else f"Mastering {_say(m.outcome)}: {m.error}"),
            detail={"outcome": m.outcome, "securities": m.securities, "new_securities": m.new_securities}))
    told = [e for e in recorded if e.event == "dependent_told"]
    for e in told:
        how = "its wait closed" if e.detail.get("how") == "wait_closed" else "its load started"
        events.append(RunEvent(event="dependent_told", at=e.at, detail=dict(e.detail),
                               words=f"Dependent feed {e.detail.get('code')} told: {how}."))
    if checked is None and row.arrival_outcome is not None and row.status == "released" and not told:
        not_recorded.append("dependent feeds told")

    events.extend(_breaches(session, load_id))
    events.sort(key=lambda e: e.at)  # stable: equal times keep the order above (A5)
    return TimelineShown(load_id=load_id, feed_id=load.feed_id, feed_code=feed.code, purpose=row.purpose, status=row.status,
                         events=events, not_recorded=not_recorded,
                         note=f"{NOT_RECORDED_NOTE}: {', '.join(not_recorded)}." if not_recorded else None)


def _breaches(session: Session, load_id: UUID) -> list[RunEvent]:
    """A4: the breaches of the load, and the due breaches the load closed."""
    closures = {c.breach_id: c for c in session.scalars(select(BreachClosureRow).join(
        SlaBreachRow, SlaBreachRow.id == BreachClosureRow.breach_id).where(
        or_(SlaBreachRow.load_id == load_id, BreachClosureRow.load_id == load_id)))}
    breaches = list(session.scalars(select(SlaBreachRow).where(
        or_(SlaBreachRow.load_id == load_id, SlaBreachRow.id.in_(list(closures)))).order_by(SlaBreachRow.opened_at)))
    if not breaches:
        return []
    sends = list(session.scalars(select(EscalationSendRow).where(EscalationSendRow.breach_id.in_([b.id for b in breaches]))
                                 .order_by(EscalationSendRow.sent_at, EscalationSendRow.side, EscalationSendRow.level)))
    reached = session.execute(select(EscalationTeamSendRow.escalation_send_id, EscalationTeamSendRow.team_id,
                                     EscalationTeamSendRow.team_version)
                              .where(EscalationTeamSendRow.escalation_send_id.in_([s.id for s in sends]))).all()
    versions = {(r.team_id, r.team_version) for r in reached}
    names = {(t.team_id, t.version): t.name for t in session.scalars(select(TeamRow).where(
        tuple_(TeamRow.team_id, TeamRow.version).in_(list(versions))))} if versions else {}
    teams_of: dict[UUID, list[str]] = {}
    for r in reached:
        name = names.get((r.team_id, r.team_version), str(r.team_id))
        if name not in teams_of.setdefault(r.escalation_send_id, []):
            teams_of[r.escalation_send_id].append(name)
    out: list[RunEvent] = []
    for b in breaches:
        name = EVENT_NAMES.get(b.event, _say(b.event))
        out.append(RunEvent(event="breach_opened", at=b.opened_at,
                            words=f"SLA breach opened: {name} (breached at {_when(b.breached_at)}). {b.detail}",
                            detail={"breach_id": str(b.id), "event": b.event, "breached_at": b.breached_at.isoformat()}))
        for s in (s for s in sends if s.breach_id == b.id):
            teams = sorted(teams_of.get(s.id, []), key=str.lower)
            whom = ", ".join(teams) if teams else ", ".join([*s.recipients, *map(str, s.contacts)]) or "nobody"
            provider = " (provider side)" if s.side == "sender" else ""
            out.append(RunEvent(event="level_sent", at=s.sent_at, words=f"{name}, level {s.level}{provider} sent to {whom}.",
                                detail={"breach_id": str(b.id), "event": b.event, "level": s.level, "side": s.side,
                                        "teams": teams, "users": list(s.recipients)}))
        closure = closures.get(b.id)
        if closure is not None:
            out.append(RunEvent(event="breach_closed", at=closure.closed_at,
                                words=f"SLA breach closed: {name}, {_say(closure.reason)}.",
                                detail={"breach_id": str(b.id), "event": b.event, "reason": closure.reason}))
    return out
