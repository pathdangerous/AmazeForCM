"""Phase 7.41: external jobs (plan docs/plans/phase-7.41.md). No model call.

POST /api/external/jobs/{code}/runs        T3: another system, header X-Amaze-Service-Key (no dev identity is read): one report
                                           {business_date, outcome finished|failed, detail?}. 201 run_recorded, 200
                                           already_recorded; refused (7.34's shape, {"detail": {"outcome", "message"}}):
                                           503 service_key_not_set, 401 bad_service_key, 404 job_not_found, 422
                                           date_in_future, 409 report_after_finished (A5). After a committed finished report
                                           the open waits of the feeds that depend on the job are re-tried (A7).
GET  /api/amaze/external-jobs              T4: any backend role: external_jobs_listed (each job, its owner team, its last 7
                                           reports; the teams).
POST /api/amaze/external-jobs              T4: the backend team: external_job_saved (version 1); 422 team_not_found,
                                           code_taken or a bad code.
POST /api/amaze/external-jobs/{job_id}     T4: the backend team: external_job_saved (the next version); 404 job_not_found.
"""

from __future__ import annotations

import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from apps.api.deps import backend_team_user, backend_user, get_daily_fetch, get_db_session
from apps.api.service_auth import require_service_key
from apps.api.transactions import in_transaction, read
from core import clock
from core.domain.external_jobs import ExternalJobEdit, ExternalJobInput, ExternalJobReport
from core.steps.external_jobs import (AlreadyRecorded, DateInFuture, ExternalJobSaved, ExternalJobsListed, JobNotFound,
                                      ReportAfterFinished, RunRecorded, add_external_job, edit_external_job,
                                      list_external_jobs, report_run)
from ports.identity.base import User

log = logging.getLogger(__name__)
DbSession = Annotated[Session, Depends(get_db_session)]

external_router = APIRouter(prefix="/api/external", tags=["external-jobs"])
router = APIRouter(prefix="/api/amaze", tags=["external-jobs"], dependencies=[Depends(backend_user)])

REFUSED = {JobNotFound: 404, DateInFuture: 422, ReportAfterFinished: 409}


def _refuse(result) -> None:
    status = REFUSED.get(type(result))
    if status is not None:
        raise HTTPException(status_code=status, detail={"outcome": result.outcome, "message": result.message})


def _kick(request: Request, result: RunRecorded) -> None:
    """A7: after the commit. A failed kick is logged; the answer stays 201 (the SLA check re-tries the waits anyway)."""
    if not result.retry_feeds:
        return
    from apps.api.jobs import kick_job_waits

    try:
        kick_job_waits(request.app.state.scheduler, get_daily_fetch(request), result.retry_feeds, code=result.job_code)
    except Exception:
        log.exception("the re-try of the waits on external job %s failed; the SLA check re-tries them", result.job_code)


@external_router.post("/jobs/{code}/runs", dependencies=[Depends(require_service_key)], status_code=201,
                      response_model=RunRecorded | AlreadyRecorded)
def report_job_run(code: str, body: ExternalJobReport, session: DbSession, request: Request):
    result = in_transaction(session, lambda: report_run(session, code=code, report=body, now=clock.now(),
                                                        today=clock.utc_today()))
    _refuse(result)
    if isinstance(result, AlreadyRecorded):
        return JSONResponse(status_code=200, content=result.model_dump(mode="json"))
    _kick(request, result)
    return result


@router.get("/external-jobs", response_model=ExternalJobsListed)
def get_external_jobs(session: DbSession):
    return read(session, lambda: list_external_jobs(session))


@router.post("/external-jobs", response_model=ExternalJobSaved)
def post_external_job(body: ExternalJobInput, session: DbSession, user: Annotated[User, Depends(backend_team_user)]):
    return in_transaction(session, lambda: add_external_job(session, job=body, user_id=user.id))


@router.post("/external-jobs/{job_id}", response_model=ExternalJobSaved)
def post_external_job_version(job_id: UUID, body: ExternalJobEdit, session: DbSession,
                              user: Annotated[User, Depends(backend_team_user)]):
    result = in_transaction(session, lambda: edit_external_job(session, job_id=job_id, job=body, user_id=user.id))
    _refuse(result)
    return result
