"""A team (phase 7.39; migration 0059): who an SLA level reaches. Master data, a person's setting, never a proposal; versioned
per team (team_id stable), append-only. Members are app users and/or 7.31b contacts; at least one.

TeamInput is what a person enters; its group email check is the database's own (ck_teams_group_email). Team is a stored version.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator, model_validator

from core.domain.contacts import EMAIL, Side

Text200 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
UserId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class TeamInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: Text200
    side: Side
    group_email: Annotated[str, StringConstraints(strip_whitespace=True, max_length=320)] | None = None
    on_call: Annotated[str, StringConstraints(strip_whitespace=True, max_length=50)] | None = None  # the support mobile
    users: list[UserId] = []
    contacts: list[UUID] = []

    @field_validator("group_email", "on_call", mode="before")
    @classmethod
    def _blank_is_none(cls, value):
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("group_email")
    @classmethod
    def _email_shape(cls, value: str | None) -> str | None:
        if value is not None and not EMAIL.fullmatch(value):
            raise ValueError(f"{value!r} is not an email address (name@domain.example)")
        return value

    @model_validator(mode="after")
    def _members(self) -> TeamInput:
        if not self.users and not self.contacts:
            raise ValueError("a team needs at least one member (a user or a contact)")
        if len(set(self.users)) != len(self.users) or len(set(self.contacts)) != len(self.contacts):
            raise ValueError("a member is named twice")
        return self


class Team(TeamInput):
    model_config = ConfigDict(extra="forbid", frozen=True, from_attributes=True)

    id: UUID
    team_id: UUID
    version: int
    created_at: datetime
    decided_by: str
