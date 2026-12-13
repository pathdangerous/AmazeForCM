"""A feed's dependencies (phase 7.32a; migration 0049): the registered feeds it waits for before it is loaded.

DependenciesInput is what a person sends (the whole list; empty removes every dependency). DependencyVersion is a stored
version, with each named feed's code. OpenWait is a fetch-and-load that waits for a dependency's release."""

from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class DependenciesInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    depends_on: list[UUID] = Field(default_factory=list, max_length=20)


class SuccessorsInput(BaseModel):
    """Phase 7.40, T4: Runs before, the whole list (empty removes this feed from every successor)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    runs_before: list[UUID] = Field(default_factory=list, max_length=20)


class DependencyFeed(BaseModel):
    model_config = ConfigDict(frozen=True)

    feed_id: UUID
    code: str  # "(deleted feed)" when an old version names a feed deleted since
    name: str


class DependencyVersion(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    feed_id: UUID
    version: int
    created_at: datetime
    decided_by: str
    depends_on: list[DependencyFeed]


class OpenWait(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    feed_id: UUID
    business_date: date
    waiting_on: list[DependencyFeed]
    at: datetime
