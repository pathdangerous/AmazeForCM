"""External jobs (phase 7.41; plan docs/plans/phase-7.41.md, assumptions 1 to 7 and 13). No model call: a job is master data a
person sets (a change is a new version, rule 7), and a report is a job telling Amaze it ran; neither is a proposal.

report_run(...)           T3, POST /api/external/jobs/{code}/runs (the service key is checked by the API first, A6):
                          run_recorded (201) | already_recorded (200) | job_not_found (404) | date_in_future (422) |
                          report_after_finished (409), in that order (A5). Under the job's advisory lock.
list_external_jobs(...)   external_jobs_listed: each job's current version, owner team and last 7 reports; the teams.
add_external_job(...)     external_job_saved (version 1); InvalidExternalJob (422: team_not_found, code_taken).
edit_external_job(...)    external_job_saved (the next version; the code is kept) | job_not_found (404).
The step flushes; the caller commits.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from core.domain.external_jobs import ExternalJob, ExternalJobEdit, ExternalJobInput, ExternalJobReport, ExternalJobRun
from core.repositories.dependencies import DependencyRepository
from core.repositories.external_jobs import ExternalJobRepository
from core.repositories.teams import TeamRepository
from core.steps.errors import StepInputError
from core.steps.result import StepResult

LAST_REPORTS = 7  # A13: the page shows each job's last 7 reports
FUTURE_DAYS = 1  # A5: a business date more than one day after today (UTC) is refused


# ---------------------------------------------------------------- T3: a job reports a run


class RunRecorded(StepResult):
    outcome: Literal["run_recorded"] = "run_recorded"
    job_code: str
    run: ExternalJobRun
    # A7: the feeds whose current dependency version names the job, re-tried after the commit (a finished report only);
    # not part of the answer: the caller is another system
    retry_feeds: list[UUID] = Field(default_factory=list, exclude=True)


class AlreadyRecorded(StepResult):
    """The same outcome as the latest report for that job and date: nothing written; the report already held is returned."""

    outcome: Literal["already_recorded"] = "already_recorded"
    job_code: str
    run: ExternalJobRun


class JobNotFound(StepResult):
    outcome: Literal["job_not_found"] = "job_not_found"
    message: str


class DateInFuture(StepResult):
    outcome: Literal["date_in_future"] = "date_in_future"
    message: str


class ReportAfterFinished(StepResult):
    outcome: Literal["report_after_finished"] = "report_after_finished"
    message: str


def report_run(session: Session, *, code: str, report: ExternalJobReport, now: datetime,
               today: date) -> RunRecorded | AlreadyRecorded | JobNotFound | DateInFuture | ReportAfterFinished:
    """`now` is when Amaze received the report (reported_at); `today` is core/clock.utc_today()."""
    repo = ExternalJobRepository(session)
    job = repo.by_code(code)
    if job is None:
        return JobNotFound(message=f"No external job has the code {code!r}.")
    if report.business_date > today + timedelta(days=FUTURE_DAYS):
        return DateInFuture(message=f"The business date {report.business_date.isoformat()} is more than {FUTURE_DAYS} day "
                                    f"after today ({today.isoformat()}, UTC).")
    repo.lock(job.job_id)  # the guard takes the same lock: the latest report read here holds until the commit
    runs = repo.runs_for_date(job.job_id, report.business_date)
    latest = runs[-1] if runs else None
    if latest is not None and latest.outcome == "finished" and report.outcome == "failed":
        return ReportAfterFinished(message=f"{job.code} already reported finished for {report.business_date.isoformat()} "
                                           f"at {latest.reported_at.astimezone(UTC):%H:%M} UTC; a failed report cannot "
                                           f"follow it.")
    if latest is not None and latest.outcome == report.outcome:
        return AlreadyRecorded(job_code=job.code, run=latest)
    run = repo.add_run(job_id=job.job_id, business_date=report.business_date, outcome=report.outcome, reported_at=now,
                       detail=report.detail)
    retry = DependencyRepository(session).dependents_of_job(job.job_id) if run.outcome == "finished" else []
    return RunRecorded(job_code=job.code, run=run, retry_feeds=retry)


# ---------------------------------------------------------------- T4: the External jobs page


class InvalidExternalJob(StepInputError):
    """A job the input cannot refuse by itself (422). `outcome` names it; the message says what is wrong."""

    def __init__(self, outcome: str, message: str):
        super().__init__(message)
        self.outcome = outcome


class TeamChoice(BaseModel):
    model_config = ConfigDict(frozen=True)

    team_id: UUID
    name: str


class ExternalJobShown(BaseModel):
    model_config = ConfigDict(frozen=True)

    job: ExternalJob
    owner_team: str
    last_reports: list[ExternalJobRun]  # newest first, at most LAST_REPORTS


class ExternalJobsListed(StepResult):
    outcome: Literal["external_jobs_listed"] = "external_jobs_listed"
    jobs: list[ExternalJobShown]
    teams: list[TeamChoice]  # who may own a job (each team's current version), by name


class ExternalJobSaved(StepResult):
    outcome: Literal["external_job_saved"] = "external_job_saved"
    job: ExternalJob


def list_external_jobs(session: Session) -> ExternalJobsListed:
    repo = ExternalJobRepository(session)
    teams = TeamRepository(session).list_current()
    names = {t.team_id: t.name for t in teams}
    return ExternalJobsListed(
        jobs=[ExternalJobShown(job=j, owner_team=names.get(j.owner_team_id, "(unknown team)"),
                               last_reports=repo.latest_runs(j.job_id, LAST_REPORTS)) for j in repo.list_current()],
        teams=[TeamChoice(team_id=t.team_id, name=t.name) for t in teams])


def _check_team(session: Session, team_id: UUID) -> None:
    if TeamRepository(session).current(team_id) is None:
        raise InvalidExternalJob("team_not_found", f"team_not_found: no team {team_id}")


def add_external_job(session: Session, *, job: ExternalJobInput, user_id: str) -> ExternalJobSaved:
    _check_team(session, job.owner_team_id)
    repo = ExternalJobRepository(session)
    if repo.by_code(job.code) is not None:
        raise InvalidExternalJob("code_taken", f"code_taken: {job.code!r} is already an external job")
    edit = ExternalJobEdit(name=job.name, owner_team_id=job.owner_team_id, description=job.description)
    return ExternalJobSaved(job=repo.add_version(job=edit, code=job.code, decided_by=user_id))


def edit_external_job(session: Session, *, job_id: UUID, job: ExternalJobEdit,
                      user_id: str) -> ExternalJobSaved | JobNotFound:
    repo = ExternalJobRepository(session)
    current = repo.current(job_id)
    if current is None:
        return JobNotFound(message=f"No external job {job_id}.")
    _check_team(session, job.owner_team_id)
    return ExternalJobSaved(job=repo.add_version(job=job, code=current.code, decided_by=user_id, job_id=job_id))
