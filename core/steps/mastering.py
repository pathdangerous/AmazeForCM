"""Mastering a released load of the security master source (phase 7.37a; plan docs/plans/phase-7.37a.md, A6 to A15).

Deterministic code, like step 13: no model call, no clock. A released load's standard records become the security master:

- securities: one internal ID per provider id (ID_BB_GLOBAL, the FIGI). In 7.37a a security is recognised across loads by
  that id only: the same FIGI keeps its ID, a new one gets the next ID (matching on other identifiers is 7.37b).
- security_xref: each non-empty section A value that is new or changed for its security and identifier type.
- security_master (B, C, D), security_equity (E), security_issuer (J): a new version only when a value of that table changed.
- security_events: a security of the provider in the latest load before but not in this one is not_in_latest_load; one that
  comes back is in_latest_load. Nothing is ever deleted.
- mastering_runs: one row per load, mastered (with counts) or mastering_failed (with the error); a failure tells the backend
  team ("Mastering failed: <feed code>").

Values are read by the element key the section map names for each mnemonic (fixtures/masters/bbg_sections.json, `elements`);
a field whose element is not in a record is absent. A row with no provider id is skipped and counted; the same provider id
twice in one load fails the mastering. Every row of a released load is mastered, flagged rows included.

master_load() is called by the job after the transaction that released the load, in a transaction of its own, so a mastering
failure never un-releases the load. Locks: the feed row, then the advisory lock 'amaze_security_master'; what was mastered is
read after both. Typed results: mastered, mastering_failed, already_mastered, not_released, not_a_master_source.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Literal
from uuid import UUID

from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from core.repositories.feeds import FeedRepository
from core.repositories.loads import LoadRepository
from core.repositories.master_sources import MasterSourceRepository
from core.repositories.masters import SECTION_ROWS, MasterRepository
from core.repositories.standard_records import StandardRecordRepository
from core.steps.master_sections import load_sections, table_fields
from core.steps.result import StepResult
from ports.notify.base import Notifier


class Mastered(StepResult):
    outcome: Literal["mastered"] = "mastered"
    load_id: UUID
    securities: int
    new_securities: int
    versions: int
    gone: int
    skipped_rows: int


class MasteringFailed(StepResult):
    outcome: Literal["mastering_failed"] = "mastering_failed"
    load_id: UUID
    error: str


class AlreadyMastered(StepResult):
    outcome: Literal["already_mastered"] = "already_mastered"
    load_id: UUID


class NotReleased(StepResult):
    outcome: Literal["not_released"] = "not_released"
    load_id: UUID
    status: str


class NotAMasterSource(StepResult):
    outcome: Literal["not_a_master_source"] = "not_a_master_source"
    load_id: UUID
    feed_id: UUID


MasteringResult = Mastered | MasteringFailed | AlreadyMastered | NotReleased | NotAMasterSource


class MasteringError(Exception):
    """A load that cannot be mastered (the same provider id twice). Recorded as mastering_failed, never raised further."""


def master_load(session: Session, *, load_id: UUID, notifier: Notifier, backend_team: Sequence[str]) -> MasteringResult:
    """LoadNotFound for an unknown load. Flushes; the caller commits."""
    feed_id = LoadRepository(session).get(load_id).feed_id
    feed = FeedRepository(session).lock(feed_id)
    source = MasterSourceRepository(session).current(feed_id)
    if source is None or source.kind is None:
        return NotAMasterSource(load_id=load_id, feed_id=feed_id)
    repo = MasterRepository(session)
    repo.lock()
    load = LoadRepository(session).get(load_id)
    if load.status != "released":
        return NotReleased(load_id=load_id, status=load.status)
    if repo.run_for(load_id) is not None:
        return AlreadyMastered(load_id=load_id)
    try:
        with session.begin_nested():  # all of it or nothing: a failure leaves only its run row
            counts = _master(session, repo, provider=source.provider, feed_id=feed_id, load_id=load_id)
            repo.add_run(load_id=load_id, feed_id=feed_id, outcome="mastered", **counts)
    except MasteringError as exc:
        return _failed(repo, notifier, backend_team, feed_code=feed.code, feed_id=feed_id, load_id=load_id, error=str(exc))
    except DBAPIError as exc:  # a guard refused a row: named, never a half-written master
        return _failed(repo, notifier, backend_team, feed_code=feed.code, feed_id=feed_id, load_id=load_id,
                       error=str(exc.orig).splitlines()[0])
    return Mastered(load_id=load_id, **counts)


def record_mastering_failure(session: Session, *, load_id: UUID, error: str, notifier: Notifier,
                             backend_team: Sequence[str]) -> MasteringResult:
    """The job's last resort, in a new transaction, when master_load() itself raised: the failure is recorded and told,
    unless the load was mastered meanwhile or is not the source's released load (then that typed result, nothing written)."""
    feed_id = LoadRepository(session).get(load_id).feed_id
    feed = FeedRepository(session).lock(feed_id)
    source = MasterSourceRepository(session).current(feed_id)
    if source is None or source.kind is None:
        return NotAMasterSource(load_id=load_id, feed_id=feed_id)
    repo = MasterRepository(session)
    repo.lock()
    load = LoadRepository(session).get(load_id)
    if load.status != "released":
        return NotReleased(load_id=load_id, status=load.status)
    if repo.run_for(load_id) is not None:
        return AlreadyMastered(load_id=load_id)
    return _failed(repo, notifier, backend_team, feed_code=feed.code, feed_id=feed_id, load_id=load_id, error=error)


def _failed(repo: MasterRepository, notifier: Notifier, backend_team: Sequence[str], *, feed_code: str, feed_id: UUID,
            load_id: UUID, error: str) -> MasteringFailed:
    error = error.strip() or "Mastering failed."
    repo.add_run(load_id=load_id, feed_id=feed_id, outcome="mastering_failed", error=error)
    for person in backend_team:
        notifier.notify(recipient=person, subject=f"Mastering failed: {feed_code}",
                        body=f"The released load of {feed_code} was not mastered: {error} The load stays released.",
                        link=f"#/feed/{feed_id}")
    return MasteringFailed(load_id=load_id, error=error)


def _text(value: Any) -> str | None:
    """A section A value as the cross-reference holds it; None for no value."""
    if value is None:
        return None
    shown = str(value).strip()
    return shown or None


def _master(session: Session, repo: MasterRepository, *, provider: str, feed_id: UUID, load_id: UUID) -> dict[str, int]:
    sections = load_sections()
    elements = sections["elements"]
    id_element = elements[sections["provider_id"]]
    xref_fields = [f["mnemonic"] for s in sections["sections"] if s["table"] == "security_xref" for f in s["fields"]]
    tables = {table: table_fields(table) for table in SECTION_ROWS}

    rows: dict[str, tuple[int, dict[str, Any]]] = {}
    skipped, twice = 0, None
    for record in StandardRecordRepository(session).iter_for_load(load_id):  # read to the end: the cursor closes there
        provider_id = _text(record.values.get(id_element))
        if provider_id is None:
            skipped += 1
        elif provider_id in rows:
            twice = twice or (f"{sections['provider_id']} {provider_id} appears more than once in the load "
                              f"(rows {rows[provider_id][0]} and {record.row_number}).")
        else:
            rows[provider_id] = (record.row_number, record.values)
    if twice:
        raise MasteringError(twice)

    known = repo.ids_of(provider)
    present: dict[str, dict[str, Any]] = {}
    new = 0
    for provider_id, (_, values) in rows.items():
        internal_id = known.get(provider_id)
        if internal_id is None:
            internal_id = repo.new_security(provider=provider, provider_id=provider_id, feed_id=feed_id, load_id=load_id)
            new += 1
        present[internal_id] = values
    base = {"load_id": load_id, "feed_id": feed_id}

    xref = repo.current_xref()
    repo.add_xref([{**base, "internal_id": i, "id_type": m, "value": v, "provider": provider}
                   for i, values in present.items() for m in xref_fields
                   if (v := _text(values.get(elements[m]))) is not None and xref.get((i, m)) != v])

    versions = 0
    for table, fields in tables.items():
        current = repo.current_fields(table)
        written = []
        for i, values in present.items():
            now = {m: values[elements[m]] for m in fields if elements[m] in values}
            version, before = current.get(i, (0, None))
            if now != before:
                written.append({**base, "internal_id": i, "version": version + 1, "fields": now})
        repo.add_versions(table, written)
        versions += len(written)

    gone = repo.gone()
    everyone = set(known.values())
    left = sorted(everyone - gone - set(present))  # in the latest load before, not in this one
    back = sorted(set(present) & gone)
    repo.add_events([{**base, "internal_id": i, "event": "not_in_latest_load"} for i in left] +
                    [{**base, "internal_id": i, "event": "in_latest_load"} for i in back])
    return {"securities": len(present), "new_securities": new, "versions": versions, "gone": len(left),
            "skipped_rows": skipped}
