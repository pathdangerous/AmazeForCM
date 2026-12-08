"""Phase 7.31: a feed's SLA by event, with escalation (plan docs/plans/phase-7.31.md). No model call.

GET  /api/amaze/feeds/{feed_id}/sla   any backend role: sla_shown (the version in force, every version, the breaches of the last
                                      30 days) or sla_not_set. The drop folder is listed after the read ends.
POST /api/amaze/feeds/{feed_id}/sla   the backend team or the exception manager: sla_saved (a new version); 422 for a bad ladder.
                                      Phase 7.39: the SLA table on teams, or the 7.31 body (converted).
POST /api/amaze/sla/check             the exception manager: "Check SLAs now", sla_checked with the counts.
"""

from __future__ import annotations

from contextlib import nullcontext
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from apps.api.deps import (backend_user, exception_manager_user, get_app_settings, get_daily_fetch, get_db_session,
                           get_identity_port, sla_setter_user)
from apps.api.jobs import DailyFetch, SlaCheck
from apps.api.transactions import in_transaction, read
from core.domain.sla import SlaInput, SlaTableInput
from core.repositories.feeds import FeedRepository
from core.steps.feed_page import stored_file_check, stored_file_waiting
from core.steps.sla import SlaResult, SlaSaved, set_sla, sla_of
from core.steps.sla_check import SlaChecked
from ports.config import Settings
from ports.identity import Identity
from ports.identity.base import User

router = APIRouter(prefix="/api/amaze", tags=["sla"], dependencies=[Depends(backend_user)])
DbSession = Annotated[Session, Depends(get_db_session)]


def backend_user_ids(identity: Identity) -> list[str]:
    """The people an SLA level may name: every dev user with a role other than requester."""
    return [u.id for u in identity.list_users() if set(u.roles) - {"requester"}]


@router.get("/feeds/{feed_id}/sla", response_model=SlaResult)
def get_sla(feed_id: UUID, session: DbSession, settings: Annotated[Settings, Depends(get_app_settings)],
            identity: Annotated[Identity, Depends(get_identity_port)]):
    def work():
        return sla_of(session, feed_id, now=datetime.now(UTC)), stored_file_check(session, FeedRepository(session).get(feed_id))

    shown, check = read(session, work)
    return shown.model_copy(update={"arrived_not_loaded": stored_file_waiting(settings.dropzone_root, check),
                                    "backend_users": backend_user_ids(identity)})


@router.post("/sla/check", response_model=SlaChecked)
def check_now(session: DbSession, _user: Annotated[User, Depends(exception_manager_user)],
              settings: Annotated[Settings, Depends(get_app_settings)],
              daily: Annotated[DailyFetch, Depends(get_daily_fetch)]) -> SlaChecked:
    """Check SLAs now (T3): the job's own check, with now = the server time, on the request's session. Each feed is its own
    transaction (check_slas commits per feed); like Load now, it stands in for the scheduled job. Phase 7.32a: the open
    dependency waits are re-tried first, as the job does."""
    return SlaCheck(session_factory=lambda: nullcontext(session), dropzone_root=settings.dropzone_root, settings=settings,
                    load_now=daily.fetch_and_load).run(now=datetime.now(UTC))


@router.post("/feeds/{feed_id}/sla", response_model=SlaSaved)
def save_sla(feed_id: UUID, body: SlaTableInput | SlaInput, session: DbSession,
             user: Annotated[User, Depends(sla_setter_user)], identity: Annotated[Identity, Depends(get_identity_port)]):
    """Phase 7.39: the SLA table (a body with `events`), or a 7.31 body, converted on the same version (plan, assumption 11)."""
    names = {u.id: u.display_name for u in identity.list_users()}
    return in_transaction(session, lambda: set_sla(session, feed_id=feed_id, sla=body, user=user,
                                                   known_users=backend_user_ids(identity), names=names))
