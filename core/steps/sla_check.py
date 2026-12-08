"""The SLA check (phase 7.31, T2; plan docs/plans/phase-7.31.md, assumptions 7 to 17; phase 7.39, plan
docs/plans/phase-7.39.md, assumptions 1 to 3 and 10).

Deterministic code: no model call, no clock of its own (`now` is a parameter), no fetch and no load. For each registered feed
whose SLA in force configures an event, in its own transaction that locks the feed row first (so two checks at once go one
after the other, and the unique keys stop a duplicate even so):

1. close  a due event (waiting_for_file, upstream_delayed; 7.31's late): the delivery of the breach's due instant has a load;
          running_long: the load is no longer received; an outcome event (7.31's failed and the four 7.39 ones): a later
          scheduled load of the feed is released.
2. open   one event per signal, the most specific (7.39, assumption 1), and only if the SLA in force configures it:
          a delivery with no load whose due + wait period is at or before `now` (7.21's matching), unless a drop-folder file
          has arrived and is not loaded: upstream_delayed while a dependency wait is open, else waiting_for_file;
          a finished scheduled load: wrong_format (held as breaking_held), empty_file (failed with the no-data-rows
          message), exceptions_over_tolerance (held by certification, no rule error), load_failed (any other failure or
          hold); a released load is success: logged only, never a breach;
          running_long: a scheduled load still received the event's SLA minutes after its received_at.
          A moment more than a day old is not opened (switching an SLA on does not page anyone about last week).
3. send   each level of an open breach whose "after" minutes have passed since the breach moment, on the ladder of the
          breach's own version (an old late breach on its waiting_for_file ladder, failed on load_failed): the
          escalation_sends row first, then each team's members are told in-app, in the same transaction. A level is sent
          once; a closed breach sends no more.

check_slas() runs it for every such feed: it reads the feeds, ends the read, lists the drop folders with no connection held,
then checks each feed in its own transaction. One feed's failure is logged and the others go on.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.domain.sla import DUE_EVENTS, OUTCOME_EVENTS, SIDES, SlaConfig, event_words, notice_line
from core.engine.run import EMPTY_FILE_MESSAGE
from core.repositories.contacts import ContactRepository
from core.repositories.dependencies import DependencyRepository
from core.repositories.feeds import FeedRepository
from core.repositories.rule_errors import RuleErrorRepository
from core.repositories.sla import SlaRepository
from core.repositories.tables import (BreachClosureRow, EscalationSendRow, EscalationTeamSendRow, LoadCertificationRow, LoadRow,
                                     SlaBreachRow)
from core.repositories.teams import TeamRepository
from core.steps.deliveries import DeliveriesShown, deliveries_for_feed
from core.steps.dependencies import wait_words
from core.steps.feed_page import StoredFileCheck, stored_file_check, stored_file_waiting
from core.steps.messages import record_message
from core.steps.result import StepResult
from ports.notify.base import Notifier

LOOKBACK = timedelta(hours=24)  # a breach moment older than this is not opened
FAILED_STATUSES = ("failed_rolled_back", "held")
log = logging.getLogger(__name__)


class FeedChecked(BaseModel):
    model_config = ConfigDict(frozen=True)

    opened: int = 0
    sent: int = 0
    closed: int = 0
    arrived_not_loaded: bool = False


class SlaChecked(StepResult):
    outcome: Literal["sla_checked"] = "sla_checked"
    now: datetime
    feeds: int  # feeds with an SLA in force that has a level
    opened: int
    sent: int
    closed: int
    arrived_not_loaded: int  # feeds whose drop folder holds a file newer than their last fetch
    waits_resumed: int = 0  # phase 7.32a: dependency waits found ready and loaded (set by the job's run)
    waits_expired: int = 0  # dependency waits whose business date was over


def _when(at: datetime) -> str:
    return f"{at:%Y-%m-%d %H:%M} UTC"


def check_feed(session: Session, *, feed_id: UUID, now: datetime, notifier: Notifier, arrived: bool = False) -> FeedChecked:
    """One feed: lock, close, open, send. Flushes; the caller commits. Nothing to do for a feed with no SLA level."""
    feed = FeedRepository(session).lock(feed_id)
    configs = SlaRepository(session)
    sla = configs.current(feed_id)
    if sla is None:
        return FeedChecked(arrived_not_loaded=arrived)
    shown = deliveries_for_feed(session, feed_id, window="30", now=now)
    deliveries = shown.rows if isinstance(shown, DeliveriesShown) else []
    closed = _close(session, feed_id, now=now, deliveries={r.due_at: r for r in deliveries})
    opened = _open(session, feed_id, sla, now=now, deliveries=deliveries, arrived=arrived)
    sent = _send(session, feed, configs, now=now, notifier=notifier)
    return FeedChecked(opened=opened, sent=sent, closed=closed, arrived_not_loaded=arrived)


def _open_rows(session: Session, feed_id: UUID) -> list[SlaBreachRow]:
    closed = select(BreachClosureRow.breach_id).where(BreachClosureRow.feed_id == feed_id)
    return list(session.scalars(select(SlaBreachRow).where(SlaBreachRow.feed_id == feed_id, SlaBreachRow.id.not_in(closed))
                                .order_by(SlaBreachRow.breached_at, SlaBreachRow.id)))


def _close(session: Session, feed_id: UUID, *, now: datetime, deliveries: dict) -> int:
    closed = 0
    for breach in _open_rows(session, feed_id):
        reason, load_id = None, None
        if breach.event in DUE_EVENTS:
            row = deliveries.get(breach.due_at)
            if row is not None and row.load_id is not None:
                reason, load_id = f"A load was received for this delivery at {_when(row.received_at)}.", row.load_id
        else:
            load = session.get(LoadRow, breach.load_id)
            if breach.event == "running_long" and load.status != "received":
                reason, load_id = f"The load finished: {load.status}.", load.id
            elif breach.event in OUTCOME_EVENTS:
                later = session.scalars(select(LoadRow).where(
                    LoadRow.feed_id == feed_id, LoadRow.purpose == "scheduled", LoadRow.status == "released",
                    LoadRow.received_at > load.received_at).order_by(LoadRow.received_at).limit(1)).first()
                if later is not None:
                    reason, load_id = f"A later load (received {_when(later.received_at)}) was released.", later.id
        if reason is not None:
            session.add(BreachClosureRow(feed_id=feed_id, breach_id=breach.id, closed_at=now, reason=reason, load_id=load_id))
            session.flush()
            closed += 1
    return closed


def outcome_event(session: Session, load: LoadRow) -> str | None:
    """Phase 7.39, assumption 1: the one event of a finished scheduled load, the most specific first; None while it runs.
    "success" for a released load (logged only: never a breach)."""
    if load.status == "released":
        return "success"
    if load.status == "held" and load.arrival_outcome == "breaking_held":
        return "wrong_format"
    if load.status == "failed_rolled_back" and load.failed_stage == "raw" and load.failure == EMPTY_FILE_MESSAGE:
        return "empty_file"
    if load.status == "held":
        cert = session.scalars(select(LoadCertificationRow.outcome).where(LoadCertificationRow.load_id == load.id)).first()
        if cert == "held_consumers_warned" and not RuleErrorRepository(session).for_load(load.id):
            return "exceptions_over_tolerance"
    if load.status in FAILED_STATUSES:
        return "load_failed"
    return None


OUTCOME_WORDS = {"wrong_format": "was held: its structure is not the one agreed",
                 "empty_file": "failed and was rolled back: the file has a header and no data rows",
                 "exceptions_over_tolerance": "was held: its trust score is below the threshold",
                 "load_failed": None}


def _open(session: Session, feed_id: UUID, sla: SlaConfig, *, now: datetime, deliveries, arrived: bool) -> int:
    found: list[tuple[str, datetime | None, UUID | None, datetime, str]] = []  # event, due_at, load_id, moment, detail
    on = set(sla.events_on())
    if on & {"waiting_for_file", "upstream_delayed"} and not arrived:
        wait = DependencyRepository(session).open_wait(feed_id)  # phase 7.32a: the breach names what the feed waits on
        event = "upstream_delayed" if wait is not None else "waiting_for_file"  # 7.39: the most specific, if configured
        waits = f" {wait_words(wait)}" if wait is not None else ""
        for row in deliveries if event in on else []:
            moment = row.due_at + timedelta(minutes=row.grace_minutes)
            if row.load_id is None and moment <= now:
                found.append((event, row.due_at, None, moment,
                              f"The delivery expected at {_when(row.due_at)} has not arrived; its {row.grace_minutes} "
                              f"minutes wait period ended at {_when(moment)}.{waits}"))
    long = sla.event("running_long")
    if on - {"waiting_for_file", "upstream_delayed"}:
        loads = session.scalars(select(LoadRow).where(LoadRow.feed_id == feed_id, LoadRow.purpose == "scheduled",
                                                      LoadRow.received_at >= now - LOOKBACK - timedelta(days=1)))
        for load in loads:
            event = outcome_event(session, load)
            if event in on:
                words = OUTCOME_WORDS[event] or ("was held" if load.status == "held" else "failed and was rolled back")
                found.append((event, None, load.id, load.finished_at or load.received_at,
                              f"The scheduled load received {_when(load.received_at)} {words}."))
            if long is not None and load.status == "received" and long.sla_minutes:
                found.append(("running_long", None, load.id, load.received_at + timedelta(minutes=long.sla_minutes),
                              f"The load received {_when(load.received_at)} is still running after "
                              f"{long.sla_minutes} minutes."))
    # one breach per due and one outcome breach per load, whatever its code (an old open late or failed is never doubled)
    known = {("due" if b.event in DUE_EVENTS else "outcome" if b.event in OUTCOME_EVENTS else b.event, b.due_at, b.load_id)
             for b in session.scalars(select(SlaBreachRow).where(SlaBreachRow.feed_id == feed_id))}
    opened = 0
    for event, due_at, load_id, moment, detail in sorted(found, key=lambda f: f[3]):
        kind = "due" if event in DUE_EVENTS else "outcome" if event in OUTCOME_EVENTS else event
        if (kind, due_at, load_id) in known or not now - LOOKBACK <= moment <= now:
            continue
        session.add(SlaBreachRow(feed_id=feed_id, event=event, due_at=due_at, load_id=load_id, sla_config_id=sla.id,
                                 breached_at=moment, opened_at=now, detail=detail))
        session.flush()
        opened += 1
    return opened


def _send(session: Session, feed, configs: SlaRepository, *, now: datetime, notifier: Notifier) -> int:
    """Each side's ladder on its own (7.31b): a level is sent once per breach and side. Phase 7.39: a level is one or more
    teams; each user member is told in-app once per send (assumption 12) and each contact member gets a message_sends row in
    the same transaction (in-app through its user, else recorded external_pending)."""
    sent = 0
    ladders: dict[UUID, SlaConfig] = {}
    contacts, teams = ContactRepository(session), TeamRepository(session)
    for breach in _open_rows(session, feed.id):
        config = ladders.setdefault(breach.sla_config_id, configs.get(breach.sla_config_id))
        ladder = config.ladder_for(breach.event)
        if ladder is None:
            continue
        done = {(side, level) for side, level in session.execute(
            select(EscalationSendRow.side, EscalationSendRow.level).where(EscalationSendRow.breach_id == breach.id))}
        for side in SIDES:
            for level, after, steps in ladder.levels(side):
                if (side, level) in done:
                    continue
                if breach.breached_at + timedelta(minutes=after) > now:
                    break  # the next levels are later still
                found = teams.current_of(s.team_id for s in steps)
                rows = sorted(((found[s.team_id], s) for s in steps if s.team_id in found),
                              key=lambda ts: (ts[0].name.lower(), str(ts[0].team_id)))
                reach: dict[UUID, list[str]] = {}  # per team, the users told through it (each user once per send, A12)
                for t, step in rows:
                    if "in_app" in step.channels:
                        reach[t.team_id] = [u for u in t.users if not any(u in got for got in reach.values())]
                users = [u for got in reach.values() for u in got]
                members = list(dict.fromkeys(c for t, step in rows if "in_app" in step.channels for c in t.contacts))
                row = EscalationSendRow(feed_id=feed.id, breach_id=breach.id, level=level, side=side, recipients=users,
                                        contacts=members, teams=[t.team_id for t, _s in rows], sent_at=now)
                session.add(row)
                session.flush()  # the row first: a second check at once waits on the feed lock, then finds it
                provider = " (provider side)" if side == "sender" else ""
                subject = f"SLA {event_words(breach.event)} level {level}{provider}: {feed.code}"
                body = (f"{breach.detail} {notice_line(breach.event, level, side, [(t.name, t.on_call, st.impact) for t, st in rows])} {after} minutes after the breach "
                        f"({_when(breach.breached_at)}).")
                link = f"#/feed/{feed.id}/schedule"
                for t, step in rows:  # phase 7.39: what each team got on each channel (email and sms are never sent)
                    for channel in step.channels:
                        address = None if channel == "in_app" else t.group_email if channel == "email" else t.on_call
                        session.add(EscalationTeamSendRow(
                            feed_id=feed.id, escalation_send_id=row.id, team_id=t.team_id, team_version=t.version,
                            channel=channel, impact=step.impact, status="sent" if channel == "in_app" else "not_sent",
                            address=address, users=reach.get(t.team_id, []) if channel == "in_app" else [],
                            subject=subject, body=body))
                session.flush()
                for person in users:
                    notifier.notify(recipient=person, subject=subject, body=body, link=link)
                for contact in contacts.current_of(members).values():
                    record_message(session, notifier, feed_id=feed.id, contact=contact, subject=subject, body=body,
                                   link=link, reason="sla_escalation", escalation_send_id=row.id)
                sent += 1
    return sent


def feeds_to_check(session: Session) -> list[tuple[UUID, StoredFileCheck | None]]:
    """Read only: every registered feed whose SLA in force has a level, and what its drop folder is compared with."""
    out = []
    for feed in FeedRepository(session).list("registered"):
        sla = SlaRepository(session).current(feed.id)
        if sla is not None and sla.events_on():
            out.append((feed.id, stored_file_check(session, feed)))
    return out


def check_slas(session_factory: Callable[[], AbstractContextManager[Session]], *, now: datetime,
               notifier_for: Callable[[Session], Notifier], dropzone_root: Path | None) -> SlaChecked:
    """Every feed with an SLA, each in its own transaction (see the module docstring). `dropzone_root` None: no folder is
    listed (no file counts as arrived)."""
    with session_factory() as session:
        feeds = feeds_to_check(session)
        session.rollback()  # end the read: the folders are listed with no connection held
    arrived = {feed_id: dropzone_root is not None and stored_file_waiting(dropzone_root, check) for feed_id, check in feeds}
    totals = FeedChecked()
    for feed_id, _check in feeds:
        with session_factory() as session:
            try:
                done = check_feed(session, feed_id=feed_id, now=now, notifier=notifier_for(session), arrived=arrived[feed_id])
                session.commit()
            except Exception:
                session.rollback()
                log.exception("the SLA check of feed %s failed", feed_id)
                continue
        totals = FeedChecked(opened=totals.opened + done.opened, sent=totals.sent + done.sent,
                             closed=totals.closed + done.closed)
    return SlaChecked(now=now, feeds=len(feeds), opened=totals.opened, sent=totals.sent, closed=totals.closed,
                      arrived_not_loaded=sum(arrived.values()))
