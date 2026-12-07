"""The SLA check (phase 7.31, T2; plan docs/plans/phase-7.31.md, assumptions 7 to 17).

Deterministic code: no model call, no clock of its own (`now` is a parameter), no fetch and no load. For each registered feed
whose SLA in force has a level, in its own transaction that locks the feed row first (so two checks at once go one after the
other, and the unique keys stop a duplicate even so):

1. close  late: the delivery of the breach's due instant has a load; running_long: the load is no longer received;
          failed: a later scheduled load of the feed is released.
2. open   late: a delivery with no load whose due + wait period is at or before `now` (7.21's matching), unless a drop-folder
          file has arrived and is not loaded; failed: a scheduled load that is failed_rolled_back or held; running_long: a
          scheduled load still received `running_long_minutes` after its received_at. A moment more than a day old is not
          opened (switching an SLA on does not page anyone about last week).
3. send   each level of an open breach whose minutes have passed since the breach moment: the escalation_sends row first,
          then each recipient is told in-app, in the same transaction. A level is sent once; a closed breach sends no more.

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

from core.domain.sla import SIDES, SlaConfig, event_words
from core.repositories.contacts import ContactRepository
from core.repositories.dependencies import DependencyRepository
from core.repositories.feeds import FeedRepository
from core.repositories.sla import SlaRepository
from core.repositories.tables import BreachClosureRow, EscalationSendRow, LoadRow, SlaBreachRow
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
        if breach.event == "late":
            row = deliveries.get(breach.due_at)
            if row is not None and row.load_id is not None:
                reason, load_id = f"A load was received for this delivery at {_when(row.received_at)}.", row.load_id
        else:
            load = session.get(LoadRow, breach.load_id)
            if breach.event == "running_long" and load.status != "received":
                reason, load_id = f"The load finished: {load.status}.", load.id
            elif breach.event == "failed":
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


def _open(session: Session, feed_id: UUID, sla: SlaConfig, *, now: datetime, deliveries, arrived: bool) -> int:
    found: list[tuple[str, datetime | None, UUID | None, datetime, str]] = []  # event, due_at, load_id, moment, detail
    if sla.late and not arrived:
        wait = DependencyRepository(session).open_wait(feed_id)  # phase 7.32a: the breach names what the feed waits on
        waits = f" {wait_words(wait)}" if wait is not None else ""
        for row in deliveries:
            moment = row.due_at + timedelta(minutes=row.grace_minutes)
            if row.load_id is None and moment <= now:
                found.append(("late", row.due_at, None, moment,
                              f"The delivery expected at {_when(row.due_at)} has not arrived; its {row.grace_minutes} "
                              f"minutes wait period ended at {_when(moment)}.{waits}"))
    if sla.failed or sla.running_long:
        loads = session.scalars(select(LoadRow).where(LoadRow.feed_id == feed_id, LoadRow.purpose == "scheduled",
                                                      LoadRow.received_at >= now - LOOKBACK - timedelta(days=1)))
        for load in loads:
            if sla.failed and load.status in FAILED_STATUSES:
                words = "was held" if load.status == "held" else "failed and was rolled back"
                found.append(("failed", None, load.id, load.finished_at or load.received_at,
                              f"The scheduled load received {_when(load.received_at)} {words}."))
            if sla.running_long and load.status == "received" and sla.running_long_minutes:
                found.append(("running_long", None, load.id,
                              load.received_at + timedelta(minutes=sla.running_long_minutes),
                              f"The load received {_when(load.received_at)} is still running after "
                              f"{sla.running_long_minutes} minutes."))
    known = {(b.event, b.due_at, b.load_id) for b in session.scalars(select(SlaBreachRow).where(SlaBreachRow.feed_id == feed_id))}
    opened = 0
    for event, due_at, load_id, moment, detail in sorted(found, key=lambda f: f[3]):
        if (event, due_at, load_id) in known or not now - LOOKBACK <= moment <= now:
            continue
        session.add(SlaBreachRow(feed_id=feed_id, event=event, due_at=due_at, load_id=load_id, sla_config_id=sla.id,
                                 breached_at=moment, opened_at=now, detail=detail))
        session.flush()
        opened += 1
    return opened


def _send(session: Session, feed, configs: SlaRepository, *, now: datetime, notifier: Notifier) -> int:
    """Each side's ladder on its own (7.31b): a level is sent once per breach and side. Users are told in-app as in 7.31; each
    contact gets a message_sends row in the same transaction (in-app through its user, else recorded external_pending)."""
    sent = 0
    ladders: dict[UUID, SlaConfig] = {}
    contacts = ContactRepository(session)
    for breach in _open_rows(session, feed.id):
        config = ladders.setdefault(breach.sla_config_id, configs.get(breach.sla_config_id))
        done = {(side, level) for side, level in session.execute(
            select(EscalationSendRow.side, EscalationSendRow.level).where(EscalationSendRow.breach_id == breach.id))}
        for side in SIDES:
            for level in config.levels(breach.event, side):
                if (side, level.level) in done:
                    continue
                if breach.breached_at + timedelta(minutes=level.minutes) > now:
                    break  # the next levels are later still
                row = EscalationSendRow(feed_id=feed.id, breach_id=breach.id, level=level.level, side=side,
                                        recipients=list(level.recipients), contacts=list(level.contacts), sent_at=now)
                session.add(row)
                session.flush()  # the row first: a second check at once waits on the feed lock, then finds it
                provider = " (provider side)" if side == "sender" else ""
                subject = f"SLA {event_words(breach.event)} level {level.level}{provider}: {feed.code}"
                body = (f"{breach.detail} Level {level.level} of the SLA, {level.minutes} minutes after the breach "
                        f"({_when(breach.breached_at)}).")
                link = f"#/feed/{feed.id}/schedule"
                for person in level.recipients:
                    notifier.notify(recipient=person, subject=subject, body=body, link=link)
                for contact in contacts.current_of(level.contacts).values():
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
