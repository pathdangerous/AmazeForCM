"""My saved queries (phase 7.27, T4; plan docs/plans/phase-7.27.md, assumptions 11 to 14). No model call.

A saved query is the user's own configuration: a spec, versioned and never deleted. Run gives the latest released data of its product;
Edit writes the next version; Archive hides it (an event). A column that left the product is said (`columns_removed`) and the query
runs without it, and without any filter or sort on it, only after the user confirms (`drop`). The saved version is never changed by
a run. Entitlement is checked on every save, edit and run, as everywhere.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy.orm import Session

from core.domain.query import (NoReleasedData, QueryColumn, QueryNotEntitled, QueryProductNotFound, QuerySpec)
from core.engine.query_compile import Compiled, compile_query
from core.repositories.errors import SavedQueryArchived, SavedQueryNotFound
from core.repositories.proposals import ProposalRepository
from core.repositories.query_runs import QueryRunRepository
from core.repositories.saved_queries import SavedCurrent, SavedQueryRepository
from core.steps.errors import StepInputError
from core.steps.product_page import IdentityLike
from core.steps.query_context import ProductContext, Refusal, product_context
from core.steps.query_run import QueryResult, Refused, run_query
from core.steps.result import StepResult
from ports.config import Settings
from ports.identity.base import User

NAME_LENGTH = 80
Status = Literal["ok", "columns_removed", "product_gone", "not_entitled", "no_released_data"]


class SavedQuery(StepResult):
    outcome: Literal["saved_query"] = "saved_query"
    id: UUID
    name: str
    product_code: str
    version: int
    spec: QuerySpec
    asks_for: str  # "5 columns · 2 filters · sorted by P/E ratio"
    created_at: datetime
    updated_at: datetime
    last_run_at: datetime | None
    status: Status
    removed: list[str]  # columns the spec uses that the product no longer has
    route: str | None  # the way to ask for access, when status is not_entitled


class Archived(StepResult):
    outcome: Literal["archived"] = "archived"


class RemovedColumn(BaseModel):
    key: str
    label: str
    in_filter: bool
    in_sort: bool


class ColumnsRemoved(StepResult):
    outcome: Literal["columns_removed"] = "columns_removed"
    columns: list[RemovedColumn]


class NothingLeft(StepResult):
    outcome: Literal["nothing_left"] = "nothing_left"


def _name(name: str) -> str:
    name = name.strip()
    if not 1 <= len(name) <= NAME_LENGTH:
        raise StepInputError(f"A name must be 1 to {NAME_LENGTH} characters")
    return name


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def asks_for(spec: QuerySpec, labels: dict[str, str]) -> str:
    parts = [_plural(len(spec.columns), "column")]
    if spec.filters:
        parts.append(_plural(len(spec.filters), "filter"))
    if spec.sort:
        parts.append("sorted by " + ", ".join(labels.get(s.column, s.column) for s in spec.sort))
    return " · ".join(parts)


def _used(spec: QuerySpec) -> list[str]:
    """Every column the spec uses, once, in the order it first appears."""
    seen: dict[str, None] = {}
    for key in [*spec.columns, *(f.column for f in spec.filters), *(s.column for s in spec.sort)]:
        seen.setdefault(key)
    return list(seen)


def _removed(spec: QuerySpec, columns: list[QueryColumn]) -> list[str]:
    known = {c.key for c in columns}
    return [k for k in _used(spec) if k not in known]


def without(spec: QuerySpec, removed: list[str]) -> QuerySpec:
    """The spec with the columns, the filters and the sort keys that use a removed column taken out."""
    gone = set(removed)
    return QuerySpec(columns=[c for c in spec.columns if c not in gone], filters=[f for f in spec.filters if f.column not in gone],
                     sort=[s for s in spec.sort if s.column not in gone])


def _own(session: Session, saved_id: UUID, user: User) -> SavedCurrent:
    current = SavedQueryRepository(session).get(saved_id)
    if current is None or current.owner_id != user.id:
        raise SavedQueryNotFound(f"No saved query {saved_id}")  # another person's is not found: its existence is hidden
    return current


def _summary(current: SavedCurrent, *, status: Status, removed: list[str], route: str | None, last_run_at: datetime | None) -> SavedQuery:
    spec = QuerySpec.model_validate(current.spec)
    return SavedQuery(id=current.id, name=current.name, product_code=current.product_code, version=current.version, spec=spec,
                      asks_for=asks_for(spec, current.labels), created_at=current.created_at, updated_at=current.updated_at,
                      last_run_at=last_run_at, status=status, removed=removed, route=route)


def _state(session: Session, current: SavedCurrent, user: User, identity: IdentityLike | None):
    """(status, removed, route, context): what the product says about this saved query now."""
    context = product_context(session, code=current.product_code, user=user, identity=identity)
    if isinstance(context, QueryProductNotFound):
        return "product_gone", [], None, context
    if isinstance(context, QueryNotEntitled):
        return "not_entitled", [], context.route, context
    if isinstance(context, NoReleasedData):
        return "no_released_data", [], None, context
    removed = _removed(QuerySpec.model_validate(current.spec), context.columns)
    return ("columns_removed" if removed else "ok"), removed, None, context


def list_saved(session: Session, *, user: User, identity: IdentityLike | None) -> list[SavedQuery]:
    rows = SavedQueryRepository(session).list_for(user.id)
    last = QueryRunRepository(session).last_run_at([r.id for r in rows]) if rows else {}
    out = []
    for current in rows:
        status, removed, route, _ = _state(session, current, user, identity)
        out.append(_summary(current, status=status, removed=removed, route=route, last_run_at=last.get(current.id)))
    return out


def _checked(session: Session, *, code: str, spec: QuerySpec, user: User, identity: IdentityLike | None):
    """The product's context and the compiled spec, or the refusal."""
    context = product_context(session, code=code, user=user, identity=identity)
    if not isinstance(context, ProductContext):
        return context
    compiled = compile_query(spec, context.columns, load_id=context.load.id)
    return compiled if not isinstance(compiled, Compiled) else (context, compiled)


def _request_of(session: Session, proposal_id: UUID | None, user: User, code: str) -> str | None:
    if proposal_id is None:
        return None
    payload = ProposalRepository(session).get(proposal_id).payload
    return payload.get("request") if payload.get("asked_by") == user.id and payload.get("product_code") == code else None


def save_query(session: Session, *, user: User, identity: IdentityLike | None, code: str, name: str, spec: QuerySpec,
               proposal_id: UUID | None = None) -> SavedQuery | Refusal:
    name = _name(name)
    checked = _checked(session, code=code, spec=spec, user=user, identity=identity)
    if not isinstance(checked, tuple):
        return checked
    context, compiled = checked
    repository = SavedQueryRepository(session)
    saved_id = repository.create(owner_id=user.id, product_id=context.product.id, product_code=code)
    repository.add_version(saved_id, version=1, name=name, spec=compiled.spec.model_dump(mode="json"), spec_hash=compiled.spec_hash,
                           labels={c.key: c.label for c in context.columns}, request=_request_of(session, proposal_id, user, code),
                           proposal_id=proposal_id, created_by=user.id)
    return _summary(repository.get(saved_id), status="ok", removed=[], route=None, last_run_at=None)


def new_version(session: Session, *, user: User, identity: IdentityLike | None, saved_id: UUID, name: str,
                spec: QuerySpec) -> SavedQuery | Refusal:
    name = _name(name)
    repository = SavedQueryRepository(session)
    repository.lock(saved_id)  # before the next version is read
    current = _own(session, saved_id, user)
    if current.archived:
        raise SavedQueryArchived(f"Saved query {saved_id} is archived")
    checked = _checked(session, code=current.product_code, spec=spec, user=user, identity=identity)
    if not isinstance(checked, tuple):
        return checked
    context, compiled = checked
    repository.add_version(saved_id, version=current.version + 1, name=name, spec=compiled.spec.model_dump(mode="json"),
                           spec_hash=compiled.spec_hash, labels={c.key: c.label for c in context.columns}, request=None,
                           proposal_id=None, created_by=user.id)
    last = QueryRunRepository(session).last_run_at([saved_id])
    return _summary(repository.get(saved_id), status="ok", removed=[], route=None, last_run_at=last.get(saved_id))


def archive_query(session: Session, *, user: User, saved_id: UUID) -> Archived:
    repository = SavedQueryRepository(session)
    repository.lock(saved_id)
    current = _own(session, saved_id, user)
    if current.archived:
        raise SavedQueryArchived(f"Saved query {saved_id} is archived")
    repository.archive(saved_id, by=user.id)
    return Archived()


def run_saved(session: Session, *, user: User, identity: IdentityLike | None, settings: Settings, saved_id: UUID,
              drop: list[str]) -> QueryResult | ColumnsRemoved | NothingLeft | Refused:
    """The latest version on the latest release. A column that left the product stops the run until the user confirms."""
    current = _own(session, saved_id, user)
    if current.archived:
        raise SavedQueryArchived(f"Saved query {saved_id} is archived")
    checked = runnable(session, current, user=user, identity=identity, drop=drop)
    if not isinstance(checked, tuple):
        return checked
    _, spec, removed = checked
    return run_query(session, code=current.product_code, spec=spec, user=user, identity=identity, settings=settings,
                     saved=(current.id, current.version), dropped=tuple(removed))


def runnable(session: Session, current: SavedCurrent, *, user: User, identity: IdentityLike | None, drop: list[str]
             ) -> tuple[ProductContext, QuerySpec, list[str]] | ColumnsRemoved | NothingLeft | Refusal:
    """The latest version's spec as it can run now, as this user (entitlement asked now), with the removed columns: or why not.
    Shared by Run (in the app) and the API (phase 7.34), so both refuse alike."""
    _, removed, _, context = _state(session, current, user, identity)
    if not isinstance(context, ProductContext):
        return context
    spec = QuerySpec.model_validate(current.spec)
    if removed:
        if not set(removed) <= set(drop):
            return ColumnsRemoved(columns=[RemovedColumn(
                key=k, label=current.labels.get(k, k), in_filter=any(f.column == k for f in spec.filters),
                in_sort=any(s.column == k for s in spec.sort)) for k in removed])
        spec = without(spec, removed)
        if not spec.columns:
            return NothingLeft()
    return context, spec, removed
