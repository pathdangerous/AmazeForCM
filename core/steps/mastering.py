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

Phase 7.37c (plan docs/plans/phase-7.37c.md, 7 to 12): a second provider, Refinitiv. The same matching, with the provider's
own id as step 1 (PERM_ID; a Refinitiv record has no FIGI); the index of known identifiers holds both providers'. Each
provider keeps its own copy: Bloomberg's is the 7.37a tables above; Refinitiv's is security_source_values (one version of an
element when its value changes; none for a first blank, a null version when a value becomes blank). Refinitiv writes no
security_events. A new Refinitiv security is a securities row of provider refinitiv (the one register of internal IDs).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from core.repositories.feeds import FeedRepository
from core.repositories.loads import LoadRepository
from core.repositories.master_sources import MasterSourceRepository
from core.repositories.masters import SECTION_ROWS, MasterRepository
from core.repositories.standard_records import StandardRecordRepository
from core.steps.gold_copy import recompute_gold
from core.steps.identifiers import problem
from core.steps.master_sections import PROVIDER, PROVIDER_IDS, load_sections, table_fields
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
    conflicts: int = 0  # 7.37b: records held as match conflicts, not mastered
    matched_by: dict[str, int] = {}  # 7.37c: records per first step that found them ('new': a new internal ID)
    gold: int = 0  # 7.37c: gold copy rows written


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
            kept = {k: counts.pop(k) for k in ("conflicts", "matched_by", "gold")}  # not counts of the run (7.37b A10)
            repo.add_run(load_id=load_id, feed_id=feed_id, outcome="mastered", **counts)
    except MasteringError as exc:
        return _failed(repo, notifier, backend_team, feed_code=feed.code, feed_id=feed_id, load_id=load_id, error=str(exc))
    except DBAPIError as exc:  # a guard refused a row: named, never a half-written master
        return _failed(repo, notifier, backend_team, feed_code=feed.code, feed_id=feed_id, load_id=load_id,
                       error=str(exc.orig).splitlines()[0])
    return Mastered(load_id=load_id, **kept, **counts)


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


def known_ids(repo: MasterRepository, provider: str) -> dict[str, str]:
    """Step 1: the provider's own id -> internal ID. The securities it first made, and (7.37c) for a provider kept in
    security_source_values, every security whose current copy holds that id."""
    known = repo.ids_of(provider)
    if provider != PROVIDER:
        element = PROVIDER_IDS[provider][0]
        for (internal_id, _), row in repo.current_source_values(provider, elements=[element]).items():
            if (value := _text(row.value)) is not None:
                known.setdefault(value, internal_id)
    return known


def _master(session: Session, repo: MasterRepository, *, provider: str, feed_id: UUID, load_id: UUID) -> dict[str, Any]:
    id_element, id_label = PROVIDER_IDS[provider]

    rows: dict[str, tuple[int, dict[str, Any]]] = {}
    skipped, twice = 0, None
    for record in StandardRecordRepository(session).iter_for_load(load_id):  # read to the end: the cursor closes there
        provider_id = _text(record.values.get(id_element))
        if provider_id is None:
            skipped += 1
        elif provider_id in rows:
            twice = twice or (f"{id_label} {provider_id} appears more than once in the load "
                              f"(rows {rows[provider_id][0]} and {record.row_number}).")
        else:
            rows[provider_id] = (record.row_number, record.values)
    if twice:
        raise MasteringError(twice)

    everyone = set(repo.ids_of(provider).values())
    index = Index(repo, known_ids(repo, provider), id_label=id_label)
    present: dict[str, dict[str, Any]] = {}
    doubted: set[str] = set()  # securities a conflict names: in doubt, never marked gone by this load
    new = conflicts = 0
    matched_by: dict[str, int] = {}
    for provider_id, (row_number, values) in rows.items():  # in row order
        found = index.resolve(provider_id, values)
        if found.conflict or (found.internal_id is not None and found.internal_id in present):
            options = sorted(found.named | ({found.internal_id} if found.internal_id else set()))
            repo.add_conflict(load_id=load_id, feed_id=feed_id, row_number=row_number, provider_id=provider_id,
                              record=values, pointed=found.pointed, options=options,
                              new_allowed=provider_id not in index.by_provider)
            doubted |= set(options)
            conflicts += 1
            continue
        internal_id = found.internal_id
        if internal_id is None:
            internal_id = repo.new_security(provider=provider, provider_id=provider_id, feed_id=feed_id, load_id=load_id)
            new += 1
            index.by_provider[provider_id] = internal_id
        step = found.first or "new"
        matched_by[step] = matched_by.get(step, 0) + 1
        present[internal_id] = values
        index.add(internal_id, values)  # a later record of this load naming it is a conflict
    versions = write_records(repo, provider=provider, feed_id=feed_id, load_id=load_id, present=present)
    gold = recompute_gold(session, present)  # 7.37c: the gold copy of what this run mastered

    left: list[str] = []
    if provider == PROVIDER:  # presence events are Bloomberg's (7.37c plan, 11)
        base = {"load_id": load_id, "feed_id": feed_id}
        gone = repo.gone()
        left = sorted(everyone - gone - set(present) - doubted)  # in the latest load before, not in this one
        back = sorted(set(present) & gone)
        repo.add_events([{**base, "internal_id": i, "event": "not_in_latest_load"} for i in left] +
                        [{**base, "internal_id": i, "event": "in_latest_load"} for i in back])
    return {"securities": len(present), "new_securities": new, "versions": versions, "gone": len(left),
            "skipped_rows": skipped, "conflicts": conflicts, "matched_by": matched_by, "gold": gold}


# Phase 7.37c: the elements that are checked identifiers, by the mnemonic their check is named by (core/steps/identifiers.py)
CHECKED = {"isin": "ID_ISIN", "cusip": "ID_CUSIP", "sedol": "ID_SEDOL1", "issuer_lei": "ID_LEI", "figi": "ID_BB_GLOBAL"}


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def write_source_values(repo: MasterRepository, *, provider: str, feed_id: UUID, load_id: UUID,
                        present: dict[str, dict[str, Any]]) -> int:
    """A provider's own copy (7.37c plan, 9): for each security and element of its record, a version when the value
    differs from the current one (a first blank: none; a value that became blank: a null version). Returns the rows."""
    current = repo.current_source_values(provider, internal_ids=present)
    rows = []
    for internal_id, values in present.items():
        for element, value in values.items():
            now = None if _blank(value) else value
            before = current.get((internal_id, element))
            if (before is None and now is None) or (before is not None and before.value == now):
                continue
            mark = problem(CHECKED[element], _text(now)) if element in CHECKED and now is not None else None
            rows.append({"internal_id": internal_id, "provider": provider, "element_key": element, "value": now,
                         "version": 1 if before is None else before.version + 1, "invalid_reason": mark,
                         "load_id": load_id, "feed_id": feed_id})
    repo.add_source_values(rows)
    return len(rows)


def write_records(repo: MasterRepository, *, provider: str, feed_id: UUID, load_id: UUID,
                  present: dict[str, dict[str, Any]]) -> int:
    """The cross-reference (each section A value new or changed, with its check's verdict) and a version of each section
    table whose values changed, for each internal ID and its record. Returns the versions written. 7.37c: a provider other
    than Bloomberg writes its own copy instead (write_source_values)."""
    if provider != PROVIDER:
        return write_source_values(repo, provider=provider, feed_id=feed_id, load_id=load_id, present=present)
    sections = load_sections()
    elements = sections["elements"]
    xref_fields = [f["mnemonic"] for s in sections["sections"] if s["table"] == "security_xref" for f in s["fields"]]
    base = {"load_id": load_id, "feed_id": feed_id}
    xref = repo.current_xref()
    repo.add_xref([{**base, "internal_id": i, "id_type": m, "value": v, "provider": provider,
                    "invalid_reason": problem(m, v)}
                   for i, values in present.items() for m in xref_fields
                   if (v := _text(values.get(elements[m]))) is not None and xref.get((i, m)) != v])
    versions = 0
    for table in SECTION_ROWS:
        fields = table_fields(table)
        current = repo.current_fields(table)
        written = []
        for i, values in present.items():
            now = {m: values[elements[m]] for m in fields if elements[m] in values}
            version, before = current.get(i, (0, None))
            if now != before:
                written.append({**base, "internal_id": i, "version": version + 1, "fields": now})
        repo.add_versions(table, written)
        versions += len(written)
    return versions


# ---------------------------------------------------------------- recognising a security (phase 7.37b, T2)

# Steps 2 to 5 (plan A5): the mnemonics each uses; all present and every checked one valid, or the step is skipped.
STEPS = {"figi": ("ID_BB_GLOBAL",), "isin_mic": ("ID_ISIN", "ID_MIC_PRIM_EXCH"), "sedol1": ("ID_SEDOL1",),
         "cusip_country": ("ID_CUSIP", "COUNTRY")}


@dataclass
class Found:
    internal_id: str | None  # the one security every step that found something agrees on
    named: set[str]  # every internal ID any step found
    conflict: bool
    pointed: list[dict[str, Any]]
    first: str | None = None  # 7.37c: the first step that found it (how it was recognised)


class Index:
    """What the master knows before the load (and what this load has mastered so far), by identifier. 7.37c: both
    providers' copies (Bloomberg's xref and COUNTRY; Refinitiv's current values of the same elements)."""

    def __init__(self, repo: MasterRepository, known: dict[str, str], *, id_label: str = "ID_BB_GLOBAL"):
        self.elements = load_sections()["elements"]
        self.id_label = id_label
        self.by_provider = dict(known)  # step 1: the provider's own id (7.37a), as delivered
        self.keys: dict[str, dict[tuple[str, ...], set[str]]] = {step: {} for step in STEPS}
        stored: dict[str, dict[str, str]] = {}
        for (internal_id, mnemonic), value in repo.current_xref().items():
            stored.setdefault(internal_id, {})[mnemonic] = value
        for internal_id, (_, fields) in repo.current_fields("security_master").items():
            if _text(fields.get("COUNTRY")) is not None:
                stored.setdefault(internal_id, {})["COUNTRY"] = _text(fields["COUNTRY"])
        for internal_id, ids in stored.items():
            self._add(internal_id, ids)
        used = {self.elements[m]: m for step in STEPS.values() for m in step}  # element -> mnemonic
        for provider in set(PROVIDER_IDS) - {PROVIDER}:  # each provider's identifiers are indexed apart
            copy: dict[str, dict[str, str]] = {}
            for (internal_id, element), row in repo.current_source_values(provider, elements=used).items():
                if (value := _text(row.value)) is not None:
                    copy.setdefault(internal_id, {})[used[element]] = value
            for internal_id, ids in copy.items():
                self._add(internal_id, ids)

    def _ids(self, values: dict[str, Any]) -> dict[str, str]:
        mnemonics = {m for used in STEPS.values() for m in used}
        return {m: v for m in mnemonics if (v := _text(values.get(self.elements[m]))) is not None}

    def _add(self, internal_id: str, ids: dict[str, str]) -> None:
        for step, key in _keys(ids):
            self.keys[step].setdefault(key, set()).add(internal_id)

    def add(self, internal_id: str, values: dict[str, Any]) -> None:
        self._add(internal_id, self._ids(values))

    def resolve(self, provider_id: str, values: dict[str, Any]) -> Found:
        ids = self._ids(values)
        known = self.by_provider.get(provider_id)
        pointed = [{"step": "provider_id", "identifiers": {self.id_label: provider_id},
                    "internal_ids": [known] if known else []}]
        for step, key in _keys(ids):
            pointed.append({"step": step, "identifiers": dict(zip(STEPS[step], key, strict=True)),
                            "internal_ids": sorted(self.keys[step].get(key, set()))})
        named = {i for p in pointed for i in p["internal_ids"]}
        conflict = len(named) > 1 or any(len(p["internal_ids"]) > 1 for p in pointed)
        first = next((p["step"] for p in pointed if p["internal_ids"]), None)
        return Found(internal_id=None if conflict or not named else next(iter(named)), named=named, conflict=conflict,
                     pointed=pointed, first=first)


def _keys(ids: dict[str, str]):
    """(step, key) for each step whose identifiers are all there and valid (an invalid value never matches)."""
    for step, mnemonics in STEPS.items():
        if all(m in ids for m in mnemonics) and not any(problem(m, ids[m]) for m in mnemonics):
            yield step, tuple(ids[m] for m in mnemonics)
