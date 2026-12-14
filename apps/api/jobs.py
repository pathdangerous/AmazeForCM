"""The daily fetch: one job, registered at every API start-up, that reads the feeds table when it runs.
Phase 5 adds GlossaryRuns: step 05's worker, started by Scheduler.run_soon() after a commit that queued
a run and at every start-up (the runs are rows in glossary_runs, so a restart loses nothing).

Carried item 3 (phase 3 plan, assumptions 17 and 18). Nothing per feed is kept in the scheduler, so an
API restart loses nothing: the new start-up registers the same job, and the job finds every feed in the
database. The Azure Functions timer (phase 8) has the same shape.

After the fetches, a requirement waiting on listed sources that have all left the catalogue becomes
no_source_found (independent review, fix 7).

Each feed is fetched in its own session and transaction. An unexpected error in one feed is rolled
back and reported; the other feeds are still fetched. source_down is an outcome, not an error.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.clock import utc_today
from core.engine.run import execute_load, plan_load
from core.repositories.errors import LoadInProgress, NotLive, RunSuperseded
from core.repositories.feed_registrations import FeedRegistrationRepository
from core.repositories.feeds import FeedRepository
from core.repositories.glossary_runs import GlossaryRunRepository
from core.repositories.go_lives import GoLiveRepository
from core.repositories.loads import LoadRepository
from core.repositories.requirements import RequirementRepository
from core.repositories.source_fetches import SourceFetchRepository
from core.repositories.upload_sources import UploadSourceRepository
from core.domain.report import Period
from core.steps.reports import report_input, subjects, tell_subject, write_report
from core.steps.s3_pick import close_if_nothing_to_pick
from core.steps.s4_fetch import fetch_file, fetch_plan, record_fetch
from core.steps.s12_arrival import (
    Recipients,
    arrival_plan,
    check_arrival,
    clear_stale_load,
    record_arrival,
    record_late_alert,
)
from core.steps.deliveries import record_missing_alerts
from core.steps.mastering import master_load, record_mastering_failure
from core.steps.s20_create_product import FinishContext, finish_scheduled_load
from core.steps.s05_glossary import builder_input, claim_run, fail_run, record_run
from ports.config import Settings
from ports.connectors import SourceConnector, get_connector
from ports.connectors.catalogue import SourceCatalogue
from ports.identity import Identity
from ports.identity.base import User
from ports.llm.base import LLMRefused, LLMUnavailable
from ports.notify import get_notifier
from ports.notify.inapp import InAppNotifier
from ports.scheduler import Scheduler
from ports.storage import BlobStore, get_blob_store

DAILY_FETCH_JOB_ID = "daily-source-fetch"
DAILY_FETCH_HOUR = 6  # UTC

log = logging.getLogger(__name__)


def catalogue_with_uploads(settings: Settings,
                           session_factory: Callable[[], AbstractContextManager[Session]]) -> SourceCatalogue:
    """The catalogue a run reads: the file catalogue and, read in a short session of their own, the sources of the
    uploaded files (phase 7.8, task 2.4). A bad file catalogue still raises, as before (the run reports it)."""
    catalogue = SourceCatalogue.load(settings.source_catalogue, settings.allowed_source_hosts())
    with session_factory() as session:
        entries = UploadSourceRepository(session).entries()
    return catalogue.with_uploads(entries)


@dataclass
class DailyFetch:
    """What the job needs. The API builds it from the settings; tests build their own."""

    session_factory: Callable[[], AbstractContextManager[Session]]
    blob_store: BlobStore
    connector_factory: Callable[[str], SourceConnector]
    backend_team: Callable[[], Sequence[str]]
    settings: Settings | None = None  # selects the notifier; None means in-app
    # 3b: release after N failed days (SOURCE_DOWN_RELEASE_DAYS). The catalogue is loaded at the start of
    # each run, so an edited catalogue applies from the next run. None means no release rule.
    catalogue_loader: Callable[[], SourceCatalogue] | None = None
    release_after_days: int = 3
    # Phase 6: the job also loads a feed that has a go-live, right after its fetch (assumption 28).
    operations: Callable[[], Sequence[str]] = lambda: []
    rule_timeout_seconds: float = 5
    load_stale_minutes: int = 30  # phase 7: a load left received this long is abandoned before the next (step 12)
    # Phase 7: who step 12 and step 15 tell or ask, the release threshold (step 15), and the worker to wake after an
    # additive change queued a glossary run (set by the API; None in a test that does not care).
    glossary_owners: Callable[[], Sequence[str]] = lambda: []
    stewards: Callable[[], Sequence[str]] = lambda: []
    roles_of: Callable[[str], Sequence[str]] = lambda user_id: ()
    display_name: Callable[[str], str] = lambda user_id: user_id
    trust_release_threshold: Decimal = Decimal("90")
    kick_glossary: Callable[[], None] | None = None
    # Phase 7.16: the moment a scheduled load is received. None (the job, always) is the moment of insert; the demo history
    # (apps/api/demo_history.py) injects a past day, so the real pipeline can run for days that are gone.
    clock: Callable[[], datetime] | None = None

    @classmethod
    def from_settings(cls, settings: Settings, identity: Identity) -> DailyFetch:
        def sessions() -> AbstractContextManager[Session]:
            from ports.db import get_sessionmaker  # resolved when the job runs, not at start-up

            return get_sessionmaker()()

        return cls(
            session_factory=sessions,
            blob_store=get_blob_store(settings),
            connector_factory=lambda name: get_connector(name, settings),
            backend_team=lambda: [u.id for u in identity.list_users() if "backend_team" in u.roles],
            settings=settings,
            catalogue_loader=lambda: catalogue_with_uploads(settings, sessions),
            release_after_days=settings.source_down_release_days,
            operations=lambda: [u.id for u in identity.list_users() if "operations" in u.roles],
            rule_timeout_seconds=settings.rule_timeout_seconds,
            load_stale_minutes=settings.load_stale_minutes,
            glossary_owners=lambda: [u.id for u in identity.list_users() if "glossary_owner" in u.roles],
            stewards=lambda: [u.id for u in identity.list_users() if "data_steward" in u.roles],
            roles_of=lambda user_id: (identity.get_user(user_id).roles if identity.get_user(user_id) else ()),
            display_name=lambda user_id: (identity.get_user(user_id).display_name if identity.get_user(user_id)
                                          else user_id),
            trust_release_threshold=settings.trust_release_threshold,
        )

    def run(self, today: date | None = None) -> dict[str, str]:
        """Fetch every registered feed, and every candidate feed a requirement currently selects (Q4).
        Returns feed code -> outcome, or "error: ..." for that feed.

        A catalogue that fails to load (phase 4 plan, assumption 36; note 4d): registered feeds are still
        fetched, with no N-day release and no closing of source lists; candidate feeds wait for the next
        run with a good catalogue; the backend team is told once per run, with the error."""
        catalogue, broken = None, None
        if self.catalogue_loader:
            try:
                catalogue = self.catalogue_loader()
            except Exception as exc:  # a bad file must not stop the registered feeds
                log.exception("the source catalogue could not be read")
                broken = exc
        with self.session_factory() as session:
            feeds = [(f.id, f.code) for f in FeedRepository(session).list_to_fetch()
                     if broken is None or f.stage == "registered"]
        if broken is not None:
            self._tell_catalogue_broken(broken)
        results: dict[str, str] = {}
        for feed_id, code in feeds:
            try:
                waits = self._gate(feed_id, by="daily job")  # phase 7.32a: a dependency not released: no fetch, no load
                results[code] = (waits.outcome if waits is not None
                                 else self._fetch_one(feed_id, today=today, catalogue=catalogue))
            except Exception as exc:  # one feed must not stop the others
                log.exception("daily fetch of feed %s failed", code)
                results[code] = f"error: {exc}"
                continue
            if results[code] == "fetched":
                try:  # a feed with a go-live is loaded right after its fetch (phase 6 plan, assumption 28)
                    self.load_feed(feed_id, today=today)
                except Exception:
                    log.exception("daily load of feed %s failed", code)
            elif results[code] == "source_down":
                try:  # step 12: late_alert, for a feed with a go-live
                    self._late_alert(feed_id)
                except Exception:
                    log.exception("late alert for feed %s failed", code)
            try:  # phase 7.21: whatever the fetch said, an expected delivery that has not come is told once
                self._missing_alerts(feed_id)
            except Exception:
                log.exception("missing-delivery alert for feed %s failed", code)
        if catalogue is not None:
            self._close_lists_with_nothing_to_pick(catalogue)
        return results

    def _fetch_one(self, feed_id: UUID, *, today: date | None, catalogue: SourceCatalogue | None) -> str:
        with self.session_factory() as session:
            notifier = get_notifier(self.settings, session=session) if self.settings else InAppNotifier(session)
            try:
                # Read, end the transaction, fetch with no connection held, lock the feed, write.
                plan = fetch_plan(session, feed_id=feed_id, today=today)
                session.rollback()
                attempt = fetch_file(plan, connector_factory=self.connector_factory, blob_store=self.blob_store)
                result = record_fetch(
                    session, attempt, notifier=notifier, backend_team=self.backend_team(), catalogue=catalogue,
                    release_after_days=self.release_after_days if catalogue else None,
                )
                session.commit()
                return result.outcome
            except Exception:
                session.rollback()
                raise

    def _now(self) -> datetime:
        return self.clock() if self.clock is not None else datetime.now(UTC)

    def _gate(self, feed_id: UUID, *, by: str):
        """Phase 7.32a, T2: for a feed with a go-live, waiting_on_dependency (and one open wait row) when a feed it depends on
        has not released data for its business date; else None (an open wait is closed). A feed with no go-live: None."""
        from core.steps.dependencies import gate

        with self.session_factory() as session:
            try:
                if GoLiveRepository(session).latest(feed_id) is None:
                    session.rollback()
                    return None
                waits = gate(session, feed_id=feed_id, now=self._now(), by=by)
                session.commit()
                return waits
            except Exception:
                session.rollback()
                raise

    def fetch_and_load(self, feed_id: UUID, *, today: date | None = None):
        """Operations' "Load now" for one feed: NotLive (409) without a go-live; phase 7.32a: waiting_on_dependency (typed,
        nothing fetched or loaded) while a dependency has not released data for the business date; else the fetch and, if it
        fetched, the load. {"fetch": outcome, "load": the load's status, or why none was made}."""
        with self.session_factory() as session:
            live = GoLiveRepository(session).latest(feed_id)
            session.rollback()
        if live is None:
            raise NotLive("This feed has no go-live: its owner has not approved it for loading")
        waits = self._gate(feed_id, by="Load now")
        if waits is not None:
            return waits
        outcome = self._fetch_one(feed_id, today=today, catalogue=None)
        if outcome != "fetched":
            return {"fetch": outcome, "load": None}
        status = self.load_feed(feed_id, today=today)
        if status == "load_in_progress":  # the job's load (or another Load now) runs: 409, as the job logs it
            raise LoadInProgress("This feed has a load in progress; try again when it has finished")
        return {"fetch": outcome, "load": status}

    def load_feed(self, feed_id: UUID, *, today: date | None = None) -> str:
        """A scheduled load of the feed's latest fetched file under its latest go-live (step 13). Returns the load's
        status, or `not_live`, `no_file`, `load_in_progress` (another load runs: the job logs it, phase 6 plan,
        assumption 33, R3). Read and create, end the transaction, execute with no session, then the locked write
        and the reports. A process that dies in between leaves the load received (plan risk 4)."""
        today = today or utc_today()
        with self.session_factory() as session:
            live = GoLiveRepository(session).latest(feed_id)
            fetch = SourceFetchRepository(session).latest_fetched(feed_id)
            if live is None or fetch is None:
                session.rollback()
                return "not_live" if live is None else "no_file"
            try:
                notifier = get_notifier(self.settings, session=session) if self.settings else InAppNotifier(session)
                clear_stale_load(session, feed_id=feed_id, stale_minutes=self.load_stale_minutes, notifier=notifier,
                                 operations=self.operations())
                received = {"received_at": self.clock()} if self.clock is not None else {}
                load = LoadRepository(session).create(feed_id=feed_id, file_ref=fetch.blob_ref, purpose="scheduled",
                                                      go_live_id=live.id, fetch_id=fetch.id, **received)
            except LoadInProgress:
                session.rollback()
                log.info("feed %s already has a load in progress; this one is not started", feed_id)
                return "load_in_progress"
            except IntegrityError:  # the other writer's received load, seen only at the unique index (G9)
                session.rollback()
                log.info("feed %s got a load in progress while this one started", feed_id)
                return "load_in_progress"
            session.commit()  # the received load is visible to everyone, so a second one is refused
            load_id = load.id
        return self._run_received(load_id, live, today)

    def rerun_held_load(self, load_id: UUID, *, reason: str, user: User, today: date | None = None):
        """Phase 7.14, T3: the rerun of a held load (plan, 2.6). start_rerun() makes the new received load (or a typed
        refusal) and commits it; then the same pipeline as any scheduled load runs it: step 12 (which leaves out only
        the held load's own hash), the engine (the feed's current waivers applied), steps 15 and 20. The result is typed:
        released, still held, or not loaded."""
        from core.repositories.certifications import LoadCertificationRepository
        from core.steps.exceptions import (
            RerunNotLoaded,
            RerunReleased,
            RerunStarted,
            RerunStillHeld,
            load_exceptions,
            start_rerun,
            tell_rerun,
        )
        from core.steps.dependencies import waiting
        from core.steps.s12_arrival import consumers_of

        with self.session_factory() as session:  # phase 7.32a: checked for the held load's own business date; no wait row
            held = LoadRepository(session).get(load_id)
            waits = waiting(session, held.feed_id, at=held.received_at)
            session.rollback()
        if waits is not None:
            return waits
        with self.session_factory() as session:
            try:
                started = start_rerun(session, load_id=load_id, reason=reason, user=user)
                live = GoLiveRepository(session).latest(LoadRepository(session).get(load_id).feed_id)
                session.commit()
            except Exception:
                session.rollback()
                raise
        if not isinstance(started, RerunStarted):
            return started
        status = self._run_received(started.load_id, live, today or utc_today())
        with self.session_factory() as session:
            try:
                new = LoadRepository(session).get(started.load_id)
                before = LoadCertificationRepository(session).for_load(load_id)
                after = LoadCertificationRepository(session).for_load(started.load_id)
                if after is None:
                    detail = (new.arrival_detail or {}).get("reason") or new.failure
                    return RerunNotLoaded(load_id=new.id, status=status, detail=detail)
                previous = before.trust_score if before else None
                result = (RerunReleased(load_id=new.id, rerun_of=load_id, trust_score=after.trust_score,
                                        previous_score=previous, waived_rows=after.waived_rows)
                          if status == "released" else
                          RerunStillHeld(load_id=new.id, rerun_of=load_id, trust_score=after.trust_score,
                                         previous_score=previous,
                                         open_groups=load_exceptions(session, new.id).total_groups))
                notifier = get_notifier(self.settings, session=session) if self.settings else InAppNotifier(session)
                tell_rerun(session, result, feed_id=new.feed_id, notifier=notifier,  # the owner and the consumers
                           consumers=consumers_of(session, new.feed_id))
                session.commit()
                return result
            except Exception:
                session.rollback()
                raise

    def _run_received(self, load_id: UUID, live, today: date) -> str:
        """Steps 12, 13, 15 and 20 on a received scheduled load: the tail of load_feed(), shared with a rerun."""
        arrival = self._check_arrival(load_id)  # step 12: read, end the read, the file with no session, locked write
        if arrival.outcome in ("resent_quarantined", "breaking_held"):  # the load ended on arrival: no engine
            return "quarantined" if arrival.outcome == "resent_quarantined" else "held"
        with self.session_factory() as session:
            plan = plan_load(session, load_id)
            session.rollback()
        outcome = execute_load(plan, blob_store=self.blob_store, rule_timeout_seconds=self.rule_timeout_seconds)
        with self.session_factory() as session:
            notifier = get_notifier(self.settings, session=session) if self.settings else InAppNotifier(session)
            try:  # steps 13, 15 and 20 in one transaction (phase 7 plan, assumption 19)
                finished = finish_scheduled_load(session, plan, outcome, context=FinishContext(
                    notifier=notifier, threshold=self.trust_release_threshold, operations=self.operations(),
                    backend_team=self.backend_team(), roles_of=self.roles_of, display_name=self.display_name))
                self._report_load(session, notifier, finished.run, live, today)
                session.commit()
            except Exception:
                session.rollback()
                raise
        if finished.run.load.status == "released":  # phase 7.37a: after the release is committed, never inside it
            self._master(finished.run.load.id)
        return finished.run.load.status

    def _master(self, load_id: UUID) -> None:
        """Phase 7.37a: master a released load of the master source in a transaction of its own (a feed that is not one is
        answered not_a_master_source, nothing written). Whatever goes wrong is recorded as mastering_failed and the backend
        team is told; the load stays released."""
        with self.session_factory() as session:
            notifier = get_notifier(self.settings, session=session) if self.settings else InAppNotifier(session)
            try:
                master_load(session, load_id=load_id, notifier=notifier, backend_team=self.backend_team())
                session.commit()
                return
            except Exception as exc:
                session.rollback()
                log.exception("mastering load %s failed", load_id)
                error = f"{type(exc).__name__}: {exc}"
        with self.session_factory() as session:
            notifier = get_notifier(self.settings, session=session) if self.settings else InAppNotifier(session)
            try:
                record_mastering_failure(session, load_id=load_id, error=error, notifier=notifier,
                                         backend_team=self.backend_team())
                session.commit()
            except Exception:
                session.rollback()
                log.exception("recording the mastering failure of load %s failed; the load stays released", load_id)

    def _check_arrival(self, load_id: UUID):
        """Step 12 on a received scheduled load: its own two transactions around the file work. An additive change
        wakes the glossary worker after the commit that queued its run."""
        with self.session_factory() as session:
            plan = arrival_plan(session, load_id=load_id)
            session.rollback()
        checked = check_arrival(plan, blob_store=self.blob_store)
        with self.session_factory() as session:
            notifier = get_notifier(self.settings, session=session) if self.settings else InAppNotifier(session)
            try:
                arrival = record_arrival(session, checked, notifier=notifier, recipients=Recipients(
                    glossary_owners=self.glossary_owners(), stewards=self.stewards(),
                    backend_team=self.backend_team(), operations=self.operations()))
                session.commit()
            except Exception:
                session.rollback()
                raise
        if arrival.outcome == "additive_parked" and self.kick_glossary is not None:
            try:
                self.kick_glossary()
            except Exception:
                log.exception("the kick after an additive change failed; the run waits for the next kick")
        return arrival

    def _late_alert(self, feed_id: UUID) -> None:
        """step 12, late_alert: the fetch of a feed with a go-live found its source down."""
        with self.session_factory() as session:
            notifier = get_notifier(self.settings, session=session) if self.settings else InAppNotifier(session)
            try:
                if GoLiveRepository(session).latest(feed_id) is None:
                    session.rollback()
                    return
                record_late_alert(session, feed_id=feed_id, notifier=notifier, operations=self.operations(),
                                  detail="The source did not answer the daily fetch.")
                session.commit()
            except Exception:
                session.rollback()
                raise

    def _missing_alerts(self, feed_id: UUID) -> None:
        """Phase 7.21: a delivery that did not arrive tells the feed's owner, once for each (core/steps/deliveries.py)."""
        with self.session_factory() as session:
            notifier = get_notifier(self.settings, session=session) if self.settings else InAppNotifier(session)
            try:
                record_missing_alerts(session, feed_id=feed_id, notifier=notifier)
                session.commit()
            except Exception:
                session.rollback()
                raise

    def _report_load(self, session: Session, notifier, run, live, today: date) -> None:
        """Assumption 27: while today is at or before hypercare_until each load is reported to the owner and
        operations; after it only a failure is, to operations and the backend team. A load that failed because the
        configuration changed since go-live also tells the owner, whose new go-live is the only way on."""
        feed = FeedRepository(session).get(run.load.feed_id)
        registration = FeedRegistrationRepository(session).current(feed.id)
        owner = registration.owner_id if registration else None
        loaded = run.load.status in ("loaded", "released", "held")  # the file's records were written (step 15 follows)
        hypercare = today <= live.hypercare_until
        failure = next((s for s in run.stages if s.outcome == "failed_rolled_back"), None)
        if loaded and hypercare:
            people = [owner, *self.operations()]
        elif not loaded:
            people = [*self.operations(), *self.backend_team()]
            if hypercare or (failure is not None and failure.reason == "configuration_changed_since_go_live"):
                people.append(owner)
        else:
            return
        word = "loaded" if loaded else "failed"
        body = (f"The scheduled load of {feed.code} {word}. Stages: "
                + ", ".join(f"{s.stage} {s.outcome}" for s in run.stages) + ".")
        if failure is not None:
            body += f" {failure.detail.get('message', failure.reason)}"
            if failure.reason == "configuration_changed_since_go_live":
                body += " The owner approves a new go-live to load this feed again."
        for person in dict.fromkeys(p for p in people if p):
            notifier.notify(recipient=person, subject=f"Load {word}: {feed.code}", body=body,
                            link=f"#/feed/{feed.id}")  # phase 7.5, P28

    def _tell_catalogue_broken(self, error: Exception) -> None:
        with self.session_factory() as session:
            notifier = get_notifier(self.settings, session=session) if self.settings else InAppNotifier(session)
            try:
                for user_id in self.backend_team():
                    notifier.notify(recipient=user_id, subject="Source catalogue could not be read",
                                    body=f"The source catalogue could not be read: {error}. Registered feeds were "
                                         "fetched; candidate feeds wait for the next run with a good catalogue.")
                session.commit()
            except Exception:
                session.rollback()
                log.exception("telling the backend team about the catalogue failed")

    def _close_lists_with_nothing_to_pick(self, catalogue: SourceCatalogue) -> None:
        """Every awaiting_source_choice requirement whose listed sources all left the catalogue becomes
        no_source_found (independent review, fix 7). Each in its own transaction; one failure does not
        stop the others."""
        with self.session_factory() as session:
            waiting = RequirementRepository(session).ids_in_status("awaiting_source_choice")
            session.rollback()
        for requirement_id in waiting:
            with self.session_factory() as session:
                notifier = get_notifier(self.settings, session=session) if self.settings else InAppNotifier(session)
                try:
                    if close_if_nothing_to_pick(session, requirement_id=requirement_id, catalogue=catalogue,
                                                notifier=notifier, backend_team=self.backend_team()):
                        log.info("requirement %s: no listed source is left in the catalogue", requirement_id)
                    session.commit()
                except Exception:
                    session.rollback()
                    log.exception("closing the source list of requirement %s failed", requirement_id)


def register_daily_fetch(scheduler: Scheduler, daily: DailyFetch) -> None:
    """Called at every start-up. The same id replaces any job with that id."""
    scheduler.schedule_daily(DAILY_FETCH_JOB_ID, daily.run, hour=DAILY_FETCH_HOUR)


# ---------------------------------------------------------------- phase 7.15: the daily and monthly reports

REPORT_JOB_ID = "reports"


@dataclass
class ReportJob:
    """Phase 7.15, T3 (plan, 2.3). Once a day (REPORT_HOUR, UTC): yesterday's daily report for every data owner, data
    steward and (phase 7.26) exception manager, and on the 1st last month's monthly report. A report that exists is skipped; each subject is told through the
    Notifier (in-app; email stays a stub); one subject's failure is logged and the others go on. The numbers are code's; the
    narrative (the agent, if any) is separate and never changes one."""

    session_factory: Callable[[], AbstractContextManager[Session]]
    blob_store: BlobStore
    stewards: Callable[[], Sequence[str]]
    agent_factory: Callable[[], object | None]  # a ReportSummariserAgent, or None: reports without a narrative
    settings: Settings | None = None
    managers: Callable[[], Sequence[str]] = lambda: []  # phase 7.26: the people who hold exception_manager

    @classmethod
    def from_settings(cls, settings: Settings, identity: Identity) -> ReportJob:
        def sessions() -> AbstractContextManager[Session]:
            from ports.db import get_sessionmaker  # resolved when the job runs, not at start-up

            return get_sessionmaker()()

        def agent():
            from agents.report_summariser import ReportSummariserAgent
            from ports.llm import get_llm_provider

            return ReportSummariserAgent(provider=get_llm_provider(settings), blob_store=get_blob_store(settings))

        return cls(session_factory=sessions, blob_store=get_blob_store(settings), agent_factory=agent, settings=settings,
                   stewards=lambda: [u.id for u in identity.list_users() if "data_steward" in u.roles],
                   managers=lambda: [u.id for u in identity.list_users() if "exception_manager" in u.roles])

    def run(self, now: datetime | None = None) -> dict[str, str]:
        """Key `kind:subject:role` -> the outcome, or `error: ...`."""
        today = (now or datetime.now(UTC)).astimezone(UTC).date()
        periods = [Period.daily(today - timedelta(days=1))]
        if today.day == 1:
            last = today - timedelta(days=1)
            periods.append(Period.monthly(last.year, last.month))
        with self.session_factory() as session:
            people = subjects(session, stewards=self.stewards(), managers=self.managers())
            session.commit()
        done: dict[str, str] = {}
        for period in periods:
            for subject, role in people:
                key = f"{period.kind}:{subject}:{role}"
                try:
                    done[key] = self._one(subject, role, period)
                except Exception as exc:  # one subject's failure never stops the others
                    log.exception("the %s report of %s (%s) failed", period.kind, subject, role)
                    done[key] = f"error: {exc}"
        return done

    def _one(self, subject: str, role: str, period: Period) -> str:
        with self.session_factory() as session:
            plan = report_input(session, subject_id=subject, role=role, period=period, settings=self.settings)
            session.commit()  # the read ends before the model is called (Agent.run() refuses a session in a transaction)
            try:
                result = write_report(session, plan=plan, agent=self.agent_factory(), generated_by="job",
                                      no_narrative_on=(LLMUnavailable, LLMRefused))
                if result.outcome != "report_exists":
                    tell_subject(get_notifier(self.settings, session=session) if self.settings else InAppNotifier(session),
                                 plan=plan, result=result)
                session.commit()
            except Exception:
                session.rollback()
                raise
        return result.outcome


def register_report_job(scheduler: Scheduler, job: ReportJob) -> None:
    """Called at every start-up, like the daily fetch: the same id replaces any job with that id."""
    scheduler.schedule_daily(REPORT_JOB_ID, job.run, hour=(job.settings or Settings(_env_file=None)).report_hour)


# ---------------------------------------------------------------- phase 7.31: the SLA check

SLA_CHECK_JOB_ID = "sla_check"


@dataclass
class SlaCheck:
    """Phase 7.31, T2 (plan docs/plans/phase-7.31.md): every SLA_TICK_MINUTES, the breaches, escalation sends and closures of
    every feed with an SLA (core/steps/sla_check.py). No model call, no fetch, no load. "Check SLAs now" runs the same code."""

    session_factory: Callable[[], AbstractContextManager[Session]]
    dropzone_root: Path | None
    settings: Settings | None = None  # selects the notifier; None means in-app
    # phase 7.32a, T3: the job's fetch-and-load, run for a dependency wait that became ready (None: waits are not re-tried)
    load_now: Callable[[UUID], object] | None = None

    @classmethod
    def from_settings(cls, settings: Settings, daily: DailyFetch | None = None) -> SlaCheck:
        def sessions() -> AbstractContextManager[Session]:
            from ports.db import get_sessionmaker  # resolved when the job runs, not at start-up

            return get_sessionmaker()()

        return cls(session_factory=sessions, dropzone_root=settings.dropzone_root, settings=settings,
                   load_now=daily.fetch_and_load if daily is not None else None)

    def run(self, now: datetime | None = None):
        from core.steps.dependencies import retry_waits
        from core.steps.sla_check import check_slas

        now = now or datetime.now(UTC)
        retried = retry_waits(self.session_factory, now=now, load=self.load_now)  # first: a loaded feed closes its breach
        checked = check_slas(self.session_factory, now=now, dropzone_root=self.dropzone_root,
                             notifier_for=lambda session: (get_notifier(self.settings, session=session) if self.settings
                                                           else InAppNotifier(session)))
        return checked.model_copy(update={"waits_resumed": retried.resumed, "waits_expired": retried.expired})


def register_sla_check(scheduler: Scheduler, check: SlaCheck, *, minutes: int) -> None:
    """Called at every start-up while SLA_CHECK_ENABLED is true: the same id replaces any job with that id."""
    scheduler.schedule_every(SLA_CHECK_JOB_ID, check.run, minutes=minutes)


# ---------------------------------------------------------------- phase 5: the glossary runs worker

GLOSSARY_RUNS_JOB_ID = "glossary-runs"
LEASE_GRACE_SECONDS = 1.0  # the later kick comes this long after the lease it waits for


@dataclass
class GlossaryRuns:
    """Step 05 in the background (phase 5 plan, assumptions 10 to 12 and 19). drain() claims and runs until
    no run waits. Each run: claim and commit; read and end the read; the model call with no connection held;
    then the locked write and commit. Safe to run twice at once: a claim takes a run once (SKIP LOCKED), and
    a late answer is discarded (RunSuperseded). The API builds it from the settings; tests build their own."""

    session_factory: Callable[[], AbstractContextManager[Session]]
    agent_factory: Callable[[], object]  # a GlossaryBuilderAgent
    owners: Callable[[], Sequence[str]]
    lease_seconds: int = 300
    settings: Settings | None = None  # selects the notifier; None means in-app

    @classmethod
    def from_settings(cls, settings: Settings, identity: Identity) -> GlossaryRuns:
        def sessions() -> AbstractContextManager[Session]:
            from ports.db import get_sessionmaker

            return get_sessionmaker()()

        def agent():
            from agents.glossary_builder import GlossaryBuilderAgent
            from ports.llm import get_llm_provider

            return GlossaryBuilderAgent(provider=get_llm_provider(settings), blob_store=get_blob_store(settings))

        return cls(session_factory=sessions, agent_factory=agent,
                   owners=lambda: [u.id for u in identity.list_users() if "glossary_owner" in u.roles],
                   lease_seconds=settings.glossary_run_lease_seconds, settings=settings)

    def drain(self) -> dict:
        """Run id -> done, failed or superseded, for every run this call took."""
        results = {}
        while True:
            with self.session_factory() as session:
                run = claim_run(session, lease_seconds=self.lease_seconds)
                session.commit()
            if run is None:
                return results
            results[run.id] = self._run_one(run)

    def lease_wait(self) -> float | None:
        """Seconds until the earliest live lease of a running run passes; None when there is none. Such a
        run may belong to a worker that died with the last process: nothing claims it before its lease."""
        with self.session_factory() as session:
            wait = GlossaryRunRepository(session).seconds_to_live_lease()
            session.rollback()
        return wait

    def _run_one(self, run) -> str:
        with self.session_factory() as session:
            notifier = get_notifier(self.settings, session=session) if self.settings else InAppNotifier(session)
            try:
                plan = builder_input(session, run)
                session.rollback()  # end the read: no connection is held during the model call
                record_run(session, plan=plan, agent=self.agent_factory(), notifier=notifier, owners=self.owners())
                session.commit()
                return "done"
            except RunSuperseded:  # another worker took it after the lease; the discard row is committed
                session.rollback()
                return "superseded"
            except Exception as exc:
                session.rollback()
                log.exception("glossary run %s failed", run.id)
                error = f"{type(exc).__name__}: {exc}"
        with self.session_factory() as session:
            try:
                fail_run(session, run=run, error=error)
                session.commit()
                return "failed"
            except RunSuperseded:
                session.rollback()
                return "superseded"


def kick_glossary_runs(scheduler: Scheduler, runs: GlossaryRuns, *, delay_seconds: float = 0.0) -> None:
    """After a commit that queued a run, and at every start-up (rows left by the last process). When the
    drain leaves a running run whose lease has not passed (its worker may have died with the last process,
    and nothing claims it before its lease), one more kick is scheduled just after the earliest such lease
    (independent review, finding 2). The scheduler keeps one waiting kick, the newest."""

    def work() -> None:
        runs.drain()
        wait = runs.lease_wait()
        if wait is not None:
            kick_glossary_runs(scheduler, runs, delay_seconds=wait + LEASE_GRACE_SECONDS)

    scheduler.run_soon(GLOSSARY_RUNS_JOB_ID, work, delay_seconds=delay_seconds)


# ---------------------------------------------------------------- phase 7.8, task 5.4: the onboarding jobs worker

ONBOARDING_JOBS_JOB_ID = "onboarding-jobs"


@dataclass
class OnboardingJobs:
    """The onboarding workspace's jobs in the background (plan assumption 33), like GlossaryRuns: drain() claims and
    runs queued jobs (and running ones whose lease passed) one by one with core.steps.onboarding.run_job, which holds
    no connection during a model call and discards a late answer. Kicked after each commit that queues a job and once
    at start-up, so jobs left by the last process are taken (resume after a restart). The glossary step's job and
    the glossary runs worker never run one run twice: a run is claimed once (its lease), and the job that finds this
    feed's run busy fails with "enter the step again". The API builds it from the settings; tests build their own."""

    session_factory: Callable[[], AbstractContextManager[Session]]
    context_factory: Callable[[], object]  # an OnboardingContext (core/steps/onboarding.py)

    @classmethod
    def from_settings(cls, settings: Settings, identity: Identity) -> OnboardingJobs:
        def sessions() -> AbstractContextManager[Session]:
            from ports.db import get_sessionmaker

            return get_sessionmaker()()

        def context():
            from apps.api.deps import step_agents
            from core.steps.onboarding import OnboardingContext
            from ports.llm import get_llm_provider

            blobs = get_blob_store(settings)
            daily = DailyFetch.from_settings(settings, identity)
            return OnboardingContext(agents=step_agents(get_llm_provider(settings), blobs), blob_store=blobs,
                                     settings=settings, identity=identity, load_now=daily.fetch_and_load,
                                     connector_factory=lambda name: get_connector(name, settings),
                                     daily_run_utc=f"{DAILY_FETCH_HOUR:02d}:00")

        return cls(session_factory=sessions, context_factory=context)

    def drain(self) -> list:
        """What each job this call took came to (JobRun), until none waits."""
        from core.steps.onboarding import run_job

        ctx = self.context_factory()
        done = []
        while True:
            ran = run_job(self.session_factory, ctx=ctx, lease_seconds=ctx.settings.onboarding_job_lease_seconds)
            if ran is None:
                return done
            done.append(ran)

    def lease_wait(self) -> float | None:
        """Seconds until the earliest live lease of a running job passes; None when there is none."""
        from core.repositories.onboarding import OnboardingJobRepository

        with self.session_factory() as session:
            wait = OnboardingJobRepository(session).seconds_to_live_lease()
            session.rollback()
        return wait


def kick_onboarding_jobs(scheduler: Scheduler, jobs: OnboardingJobs, *, delay_seconds: float = 0.0) -> None:
    """After a commit that queued an onboarding job, and at every start-up. When the drain leaves a running job with a
    live lease (a worker of the last process may have died), one more kick comes just after that lease."""

    def work() -> None:
        jobs.drain()
        wait = jobs.lease_wait()
        if wait is not None:
            kick_onboarding_jobs(scheduler, jobs, delay_seconds=wait + LEASE_GRACE_SECONDS)

    scheduler.run_soon(ONBOARDING_JOBS_JOB_ID, work, delay_seconds=delay_seconds)


# ---------------------------------------------------------------- phase 7.41: an external job reported finished

EXTERNAL_JOB_WAITS_JOB_ID = "external-job-waits"


def kick_job_waits(scheduler: Scheduler, daily: DailyFetch, feeds: Sequence[UUID], *, code: str) -> None:
    """Phase 7.41, T3 (plan, assumption 7): after the commit of a finished report, the open waits of the feeds that depend on
    the job are re-tried at once, each as the SLA check re-tries it (7.32a): a ready wait is closed and the feed's
    fetch-and-load runs. Each kick on a thread of its own; the caller logs a failed kick and answers as before."""
    if not feeds:
        return
    from core.steps.dependencies import retry_waits

    wanted = list(feeds)

    def work() -> None:
        retry_waits(daily.session_factory, now=daily._now(), load=daily.fetch_and_load, only=wanted,
                    by=f"external job {code} reported finished")

    scheduler.run_soon(EXTERNAL_JOB_WAITS_JOB_ID, work)
