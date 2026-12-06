"""Run and deliver (phase 7.27, T3; plan docs/plans/phase-7.27.md, sections 4, 5 and 7). No model call.

Every way of getting rows goes through here and through the compiler: a query's first page, the next page of a run, the whole table,
and the CSV and Excel files. Each asks product_context() first, every time: entitlement is never remembered from an earlier call.

Where it runs: the application's PostgreSQL, one SELECT over `standard_records` of one released load, in a read-only savepoint under
a statement timeout. The savepoint is always rolled back, so the caller's transaction is as it was and can then write the run's own
row. A run is a row of query_runs: the first page of a view, and each file. A refused or timed-out run is not a run.

A view pins the load it was run on, so its later pages and its files read that load even if a newer one is released meanwhile.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from core.domain.query import (BadOperatorForType, BadSpec, BadValue, NoReleasedData, QueryNotEntitled, QueryProductNotFound,
                               QuerySpec, TimedOut, TooManyRows, UnknownColumn)
from core.engine.query_compile import Compiled, compile_query
from core.repositories.errors import NotAnApprover, ProposalAlreadyDecided, ProposalNotFound, QueryRunNotFound
from core.repositories.loads import LoadRepository
from core.repositories.proposals import ProposalRepository
from core.repositories.query_runs import QueryRunRepository
from core.steps.product_page import IdentityLike
from core.steps.query_context import ProductContext, Refusal, product_context
from core.steps.result import StepResult
from ports.config import Settings
from ports.identity.base import User

DEFAULT_PAGE = 50
Kind = Literal["view", "csv", "xlsx", "json", "txt"]  # json and txt: phase 7.34
SpecRefusal = UnknownColumn | BadOperatorForType | BadValue | BadSpec
Refused = Refusal | SpecRefusal | TimedOut | TooManyRows


class QueryTimedOut(Exception):
    """PostgreSQL stopped a query at its statement timeout."""


class AsOf(BaseModel):
    load_id: UUID
    released_at: datetime


class ResultPage(BaseModel):
    keys: list[str]
    columns: list[str]  # the labels the downloads use
    data_types: list[str]
    rows: list[list[Any]]
    offset: int
    limit: int


class QueryResult(StepResult):
    outcome: Literal["query_result"] = "query_result"
    run_id: UUID
    as_of: AsOf
    rows_matched: int
    rows_total: int  # the rows of the whole table in that release
    dropped: list[str]  # columns a saved query ran without, after the user confirmed
    page: ResultPage


class ResultPageOut(StepResult):
    outcome: Literal["result_page"] = "result_page"
    run_id: UUID
    as_of: AsOf
    rows_matched: int
    page: ResultPage


class Delivered(StepResult):
    outcome: Literal["delivered"] = "delivered"
    run_id: UUID
    rows: int
    product_code: str


# ---------------------------------------------------------------- where it runs


@contextmanager
def read_only(session: Session, *, timeout_ms: int):
    """A read-only savepoint under a statement timeout, always rolled back (both settings and anything else go with it)."""
    nested = session.begin_nested()
    try:
        session.execute(text("SELECT set_config('transaction_read_only', 'on', true), "
                             "set_config('statement_timeout', CAST(:ms AS text), true)"), {"ms": int(timeout_ms)})
        yield
    finally:
        nested.rollback()


def _select_only(sql: str) -> None:
    if not sql.lstrip().upper().startswith("SELECT") or ";" in sql:  # belt and braces: the compiler only writes one SELECT
        raise ValueError("a query must be one plain SELECT")


def _timed_out(exc: DBAPIError) -> bool:
    return getattr(exc.orig, "sqlstate", None) == "57014"  # query_canceled: the statement timeout


def execute_compiled(session: Session, compiled: Compiled, *, limit: int, offset: int, timeout_ms: int) -> tuple[list[tuple], int]:
    """(one page of rows, the number of rows that match). QueryTimedOut when the database stops it."""
    _select_only(compiled.select_sql)
    _select_only(compiled.count_sql)
    try:
        with read_only(session, timeout_ms=timeout_ms):
            matched = session.execute(text(compiled.count_sql), compiled.params).scalar_one()
            rows = [tuple(r) for r in session.execute(text(compiled.select_sql),
                                                       {**compiled.params, "limit": limit, "offset": offset})]
    except DBAPIError as exc:
        if _timed_out(exc):
            raise QueryTimedOut() from None
        raise
    return rows, matched


def stream_compiled(session: Session, compiled: Compiled, *, limit: int, timeout_ms: int) -> Iterator[tuple]:
    """Every matching row up to `limit`, in batches, inside one read-only savepoint that ends when the iterator does."""
    _select_only(compiled.select_sql)
    try:
        with read_only(session, timeout_ms=timeout_ms):
            result = session.execute(text(compiled.select_sql), {**compiled.params, "limit": limit, "offset": 0},
                                     execution_options={"yield_per": 1000})
            for row in result:
                yield tuple(row)
    except DBAPIError as exc:
        if _timed_out(exc):
            raise QueryTimedOut() from None
        raise


# ---------------------------------------------------------------- helpers


def whole_table(context: ProductContext) -> QuerySpec:
    return QuerySpec(columns=[c.key for c in context.columns], filters=[], sort=[])


def page_limit(settings: Settings, limit: int | None) -> int:
    return max(1, min(limit or DEFAULT_PAGE, settings.query_page_max))


def _as_of(load) -> AsOf:
    return AsOf(load_id=load.id, released_at=load.finished_at or load.received_at)


def _page(compiled: Compiled, rows: list[tuple], offset: int, limit: int) -> ResultPage:
    return ResultPage(keys=list(compiled.keys), columns=list(compiled.labels), data_types=list(compiled.data_types),
                      rows=[list(r) for r in rows], offset=offset, limit=limit)


def _check_proposal(session: Session, proposal_id: UUID, user: User, code: str):
    """The user's own pending query proposal for this product, or the named error: another person's proposal is not found."""
    proposal = ProposalRepository(session).get(proposal_id)
    payload = proposal.payload
    if proposal.kind != "query_spec" or payload.get("asked_by") != user.id or payload.get("product_code") != code:
        raise ProposalNotFound(f"No proposal {proposal_id}")
    if proposal.status != "pending":
        raise ProposalAlreadyDecided(f"Proposal {proposal_id} is already {proposal.status}")
    if "requester" not in user.roles:
        raise NotAnApprover(f"Deciding a query proposal needs the requester role; {user.id} has {user.roles}")
    return proposal


def _owned_run(session: Session, run_id: UUID, user: User):
    run = QueryRunRepository(session).get(run_id)
    if run is None or run.user_id != user.id:
        raise QueryRunNotFound(f"No run {run_id}")  # another person's run is not found: its existence is hidden
    return run


def _pinned(session: Session, context: ProductContext, run) -> Compiled | SpecRefusal | NoReleasedData:
    """The run's own spec compiled against the load it was run on, which must still be a released one."""
    load = LoadRepository(session).get(run.load_id)
    if load.status != "released":
        return NoReleasedData()
    return compile_query(QuerySpec.model_validate(run.spec), context.columns, load_id=run.load_id)


# ---------------------------------------------------------------- run, page, deliver


def run_query(session: Session, *, code: str, spec: QuerySpec, user: User, identity: IdentityLike | None, settings: Settings,
              proposal_id: UUID | None = None, saved: tuple[UUID, int] | None = None, dropped: tuple[str, ...] = (),
              limit: int | None = None) -> QueryResult | Refused:
    """A view: the spec in the body is compiled (never the proposal's), run, and recorded. A proposal named here is the user's
    own and pending; it is approved only after the query has run, with the note `edited` if the spec differs from the proposed one."""
    context = product_context(session, code=code, user=user, identity=identity)
    if not isinstance(context, ProductContext):
        return context
    compiled = compile_query(spec, context.columns, load_id=context.load.id)
    if not isinstance(compiled, Compiled):
        return compiled
    proposal = _check_proposal(session, proposal_id, user, code) if proposal_id else None
    size = page_limit(settings, limit)
    started = time.perf_counter()
    try:
        rows, matched = execute_compiled(session, compiled, limit=size, offset=0, timeout_ms=settings.query_timeout_seconds * 1000)
    except QueryTimedOut:
        return TimedOut(seconds=settings.query_timeout_seconds)
    ms = round((time.perf_counter() - started) * 1000)
    proposed_hash, edited = None, False
    if proposal is not None:
        again = compile_query(QuerySpec.model_validate(proposal.payload["spec"]), context.columns, load_id=context.load.id)
        proposed_hash = again.spec_hash if isinstance(again, Compiled) else None
        edited = proposed_hash != compiled.spec_hash
        ProposalRepository(session).record_decision(proposal.id, user=user, decision="approved", note="edited" if edited else None)
    run = QueryRunRepository(session).add(
        user_id=user.id, product_id=context.product.id, product_code=code, load_id=context.load.id, kind="view",
        spec=compiled.spec.model_dump(mode="json"), spec_hash=compiled.spec_hash, proposed_spec_hash=proposed_hash,
        proposal_id=proposal.id if proposal else None, saved_query_id=saved[0] if saved else None,
        saved_query_version=saved[1] if saved else None, dropped=list(dropped), edited=edited, rows_matched=matched,
        rows_returned=len(rows), ms=ms)
    return QueryResult(run_id=run.id, as_of=_as_of(context.load), rows_matched=matched, rows_total=context.freshness.rows,
                       dropped=list(dropped), page=_page(compiled, rows, 0, size))


def run_page(session: Session, *, run_id: UUID, user: User, identity: IdentityLike | None, settings: Settings, offset: int,
             limit: int | None) -> ResultPageOut | Refused:
    run = _owned_run(session, run_id, user)
    context = product_context(session, code=run.product_code, user=user, identity=identity)
    if not isinstance(context, ProductContext):
        return context
    compiled = _pinned(session, context, run)
    if not isinstance(compiled, Compiled):
        return compiled
    size = page_limit(settings, limit)
    try:
        rows, matched = execute_compiled(session, compiled, limit=size, offset=max(offset, 0),
                                         timeout_ms=settings.query_timeout_seconds * 1000)
    except QueryTimedOut:
        return TimedOut(seconds=settings.query_timeout_seconds)
    return ResultPageOut(run_id=run.id, as_of=_as_of(LoadRepository(session).get(run.load_id)), rows_matched=matched,
                         page=_page(compiled, rows, max(offset, 0), size))


Writer = Callable[[list[str], list[str], Iterator[list[Any]]], None]


def _deliver(session: Session, context: ProductContext, compiled: Compiled, *, kind: Kind, user: User, settings: Settings,
             write: Writer, saved: tuple[UUID | None, int | None], api_key_id: UUID | None = None) -> Delivered | Refused:
    started = time.perf_counter()
    try:
        _, matched = execute_compiled(session, compiled, limit=0, offset=0, timeout_ms=settings.query_timeout_seconds * 1000)
        if matched > settings.query_max_rows:
            return TooManyRows(matches=matched, limit=settings.query_max_rows)
        written = [0]

        def counted() -> Iterator[list[Any]]:
            for row in stream_compiled(session, compiled, limit=settings.query_max_rows,
                                       timeout_ms=settings.query_timeout_seconds * 1000):
                written[0] += 1
                yield list(row)

        write(list(compiled.labels), list(compiled.data_types), counted())
    except QueryTimedOut:
        return TimedOut(seconds=settings.query_timeout_seconds)
    run = QueryRunRepository(session).add(
        user_id=user.id, product_id=context.product.id, product_code=context.product.code, load_id=compiled.params["load_id"],
        kind=kind, spec=compiled.spec.model_dump(mode="json"), spec_hash=compiled.spec_hash, proposed_spec_hash=None,
        proposal_id=None, saved_query_id=saved[0], saved_query_version=saved[1], dropped=[], edited=False,
        rows_matched=matched, rows_returned=written[0], ms=round((time.perf_counter() - started) * 1000), api_key_id=api_key_id)
    return Delivered(run_id=run.id, rows=written[0], product_code=context.product.code)


def deliver_spec(session: Session, context: ProductContext, spec: QuerySpec, *, kind: Kind, user: User, settings: Settings,
                 write: Writer, saved: tuple[UUID, int], api_key_id: UUID) -> Delivered | Refused:
    """Phase 7.34: a saved query's spec, already checked by the caller against an entitled context, as a file for an API call."""
    compiled = compile_query(spec, context.columns, load_id=context.load.id)
    if not isinstance(compiled, Compiled):
        return compiled
    return _deliver(session, context, compiled, kind=kind, user=user, settings=settings, write=write, saved=saved,
                    api_key_id=api_key_id)


def deliver_whole(session: Session, *, code: str, kind: Kind, user: User, identity: IdentityLike | None, settings: Settings,
                  write: Writer) -> Delivered | Refused:
    """The whole table of the latest release: the same compiler as any query."""
    context = product_context(session, code=code, user=user, identity=identity)
    if not isinstance(context, ProductContext):
        return context
    compiled = compile_query(whole_table(context), context.columns, load_id=context.load.id)
    if not isinstance(compiled, Compiled):
        return compiled
    return _deliver(session, context, compiled, kind=kind, user=user, settings=settings, write=write, saved=(None, None))


def deliver_run(session: Session, *, run_id: UUID, kind: Kind, user: User, identity: IdentityLike | None, settings: Settings,
                write: Writer) -> Delivered | Refused:
    """A file of a view's whole result: its spec on the load it was run on."""
    run = _owned_run(session, run_id, user)
    context = product_context(session, code=run.product_code, user=user, identity=identity)
    if not isinstance(context, ProductContext):
        return context
    compiled = _pinned(session, context, run)
    if not isinstance(compiled, Compiled):
        return compiled
    return _deliver(session, context, compiled, kind=kind, user=user, settings=settings, write=write,
                    saved=(run.saved_query_id, run.saved_query_version))
