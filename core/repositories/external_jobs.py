"""ExternalJobRepository: external jobs, one row per version, and their reported runs (phase 7.41, migration 0061).
Append-only; the database checks the version, the code (fixed per job, no other job's), the owner team, the job of a report
and that nothing follows a finished report for the same job and date. Repositories flush but never commit; the caller owns the
transaction. A report takes the job's advisory lock first (the guard takes the same one), so two reports of one job are
serial and the step's check of the latest report holds until the commit."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from core.domain.external_jobs import ExternalJob, ExternalJobEdit, ExternalJobRun
from core.repositories.tables import ExternalJobRow, ExternalJobRunRow


class ExternalJobRepository:
    def __init__(self, session: Session):
        self._session = session

    def add_version(self, *, job: ExternalJobEdit, code: str, decided_by: str, job_id: UUID | None = None) -> ExternalJob:
        """A new job (job_id None: version 1) or the next version of one (the code must be the job's own)."""
        latest = self.current(job_id) if job_id is not None else None
        row = ExternalJobRow(job_id=job_id or uuid4(), code=code, version=(latest.version if latest else 0) + 1,
                             decided_by=decided_by, **job.model_dump())
        self._session.add(row)
        self._session.flush()
        self._session.refresh(row)  # created_at is the database's clock
        return ExternalJob.model_validate(row)

    def current(self, job_id: UUID) -> ExternalJob | None:
        row = self._session.scalars(select(ExternalJobRow).where(ExternalJobRow.job_id == job_id)
                                    .order_by(ExternalJobRow.version.desc()).limit(1)).first()
        return None if row is None else ExternalJob.model_validate(row)

    def by_code(self, code: str) -> ExternalJob | None:
        """The current version of the job with this code (exact match)."""
        job_id = self._session.scalars(select(ExternalJobRow.job_id).where(ExternalJobRow.code == code).limit(1)).first()
        return None if job_id is None else self.current(job_id)

    def list_current(self) -> list[ExternalJob]:
        """The latest version of every job, by code."""
        latest = (select(ExternalJobRow.job_id, func.max(ExternalJobRow.version).label("version"))
                  .group_by(ExternalJobRow.job_id).subquery())
        rows = self._session.scalars(select(ExternalJobRow).join(
            latest, (ExternalJobRow.job_id == latest.c.job_id) & (ExternalJobRow.version == latest.c.version))
            .order_by(ExternalJobRow.code)).all()
        return [ExternalJob.model_validate(r) for r in rows]

    def current_of(self, job_ids: Iterable[UUID]) -> dict[UUID, ExternalJob]:
        wanted = set(job_ids)
        return {j.job_id: j for j in self.list_current() if j.job_id in wanted} if wanted else {}

    def lock(self, job_id: UUID) -> None:
        """The job's report lock (the guard of external_job_runs takes the same one)."""
        self._session.execute(text("SELECT pg_advisory_xact_lock(hashtext('amaze_external_job_runs'), hashtext(:j))"),
                              {"j": str(job_id)})

    def add_run(self, *, job_id: UUID, business_date: date, outcome: str, reported_at: datetime,
                detail: str | None) -> ExternalJobRun:
        row = ExternalJobRunRow(job_id=job_id, business_date=business_date, outcome=outcome, reported_at=reported_at,
                                detail=detail)
        self._session.add(row)
        self._session.flush()
        self._session.refresh(row)
        return ExternalJobRun.model_validate(row)

    def runs_for_date(self, job_id: UUID, business_date: date) -> list[ExternalJobRun]:
        """The job's reports for one business date, oldest first."""
        rows = self._session.scalars(select(ExternalJobRunRow).where(
            ExternalJobRunRow.job_id == job_id, ExternalJobRunRow.business_date == business_date)
            .order_by(ExternalJobRunRow.reported_at, ExternalJobRunRow.created_at))
        return [ExternalJobRun.model_validate(r) for r in rows]

    def latest_runs(self, job_id: UUID, limit: int) -> list[ExternalJobRun]:
        """The job's newest reports, newest first (any business date)."""
        rows = self._session.scalars(select(ExternalJobRunRow).where(ExternalJobRunRow.job_id == job_id)
                                     .order_by(ExternalJobRunRow.reported_at.desc(), ExternalJobRunRow.created_at.desc())
                                     .limit(limit))
        return [ExternalJobRun.model_validate(r) for r in rows]

    def latest_runs_of(self, job_ids: Sequence[UUID], limit: int) -> dict[UUID, list[ExternalJobRun]]:
        return {j: self.latest_runs(j, limit) for j in job_ids}
