"""An external job (phase 7.41; migration 0061): a job Amaze does not run, such as an upstream system's batch, that a feed may
wait for. Master data, a person's setting, never a proposal; versioned per job (job_id stable, the code fixed), append-only.
The job reports each run itself (ExternalJobReport) with the service key; a report is not a proposal either.

ExternalJobEdit is what a person changes (name, owner team, description); ExternalJobInput adds the code, for a new job.
ExternalJob is a stored version; ExternalJobRun a stored report."""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator

CODE = re.compile(r"^[A-Z0-9][A-Z0-9_.-]{0,63}$")  # the database's ck_external_jobs_code
RunOutcome = Literal["finished", "failed"]

Text200 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Text1000 = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]
Text2000 = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]


def _blank_is_none(value):
    return None if isinstance(value, str) and not value.strip() else value


class ExternalJobEdit(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: Text200
    owner_team_id: UUID
    description: Text1000 | None = None

    @field_validator("description", mode="before")
    @classmethod
    def _blank_description(cls, value):
        return _blank_is_none(value)


class ExternalJobInput(ExternalJobEdit):
    code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]

    @field_validator("code")
    @classmethod
    def _code_shape(cls, value: str) -> str:
        if not CODE.fullmatch(value):
            raise ValueError(f"{value!r} is not a job code: upper-case letters, digits, '_', '.' or '-', no spaces")
        return value


class ExternalJob(BaseModel):
    model_config = ConfigDict(frozen=True, from_attributes=True)

    id: UUID
    job_id: UUID
    code: str
    version: int
    name: str
    owner_team_id: UUID
    description: str | None
    created_at: datetime
    decided_by: str


class ExternalJobReport(BaseModel):
    """The body a job posts: POST /api/external/jobs/{code}/runs."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    business_date: date
    outcome: RunOutcome
    detail: Text2000 | None = None

    @field_validator("detail", mode="before")
    @classmethod
    def _blank_detail(cls, value):
        return _blank_is_none(value)


class ExternalJobRun(BaseModel):
    model_config = ConfigDict(frozen=True, from_attributes=True)

    id: UUID
    job_id: UUID
    business_date: date
    outcome: RunOutcome
    reported_at: datetime
    detail: str | None
    created_at: datetime
