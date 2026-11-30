"""Phase 7.23: what depends on a feed or an element, and what a change would touch (plan docs/plans/phase-7.23.md).

Read only for any backend role; no model call, nothing written. Answers are typed results, never a bare error for an expected
case (an unknown feed or element is `dependency_target_not_found`).

GET /api/amaze/feeds/{id}/dependencies              T1
GET /api/amaze/glossary/elements/{key}/dependencies  T1
POST /api/amaze/impact                              T2 (the body is {feed_id?, changes: [...]}; it reads and writes nothing)
GET /api/amaze/feeds/{id}/lineage                   T5
GET /api/amaze/glossary/usage                       T5
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from apps.api.deps import backend_user, get_app_settings, get_db_session, get_identity_port
from apps.api.transactions import read
from core.steps.impact import (
    ElementDependenciesResult,
    FeedDependenciesResult,
    Names,
    element_dependencies,
    feed_dependencies,
)
from core.steps.impact_of import ImpactRequest, ImpactResult, impact_of
from core.steps.lineage import ElementUsage, FeedLineageResult, feed_lineage, glossary_usage
from ports.config import Settings
from ports.identity import Identity

router = APIRouter(prefix="/api/amaze", tags=["impact"], dependencies=[Depends(backend_user)])
DbSession = Annotated[Session, Depends(get_db_session)]
IdentityPort = Annotated[Identity, Depends(get_identity_port)]
AppSettings = Annotated[Settings, Depends(get_app_settings)]


def names_from(identity: Identity) -> Names:
    """A person's display name, or the id when the identity port does not know them."""
    def name(user_id: str) -> str:
        user = identity.get_user(user_id)
        return user.display_name if user else user_id

    return name


@router.get("/feeds/{feed_id}/dependencies", response_model=FeedDependenciesResult)
def dependencies_of_feed(feed_id: UUID, session: DbSession, identity: IdentityPort, settings: AppSettings) -> FeedDependenciesResult:
    return read(session, lambda: feed_dependencies(
        session, feed_id, now=datetime.now(UTC), names=names_from(identity),
        pattern_window_days=settings.pattern_window_days, pattern_min_loads=settings.pattern_min_loads))


@router.get("/glossary/elements/{key}/dependencies", response_model=ElementDependenciesResult)
def dependencies_of_element(key: str, session: DbSession) -> ElementDependenciesResult:
    return read(session, lambda: element_dependencies(session, key))


@router.get("/feeds/{feed_id}/lineage", response_model=FeedLineageResult)
def lineage_of_feed(feed_id: UUID, session: DbSession, identity: IdentityPort) -> FeedLineageResult:
    """T5: file, feed, mapped elements, product columns and consumers, and the recent changes with who approved them."""
    return read(session, lambda: feed_lineage(session, feed_id, names=names_from(identity)))


@router.get("/glossary/usage", response_model=dict[str, ElementUsage])
def usage_of_glossary(session: DbSession) -> dict[str, ElementUsage]:
    """T5: for each glossary element, how many feeds map it and how many product columns are built on it."""
    return read(session, lambda: glossary_usage(session))


@router.post("/impact", response_model=ImpactResult)
def impact_of_changes(body: ImpactRequest, session: DbSession, identity: IdentityPort) -> ImpactResult:
    """What the pending changes would touch. A POST because the changes are a body; it only reads (the transaction is rolled
    back) and calls no model."""
    return read(session, lambda: impact_of(session, body, names=names_from(identity)))
