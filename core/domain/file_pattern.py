"""A drop-folder feed's file-name pattern (phase 7.35; migration 0052). FilePatternInput is what a person sends (null or blank:
no pattern); FilePatternVersion is a stored version (pattern None: no pattern, today's behaviour)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class FilePatternInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    pattern: str | None = Field(default=None, max_length=200)


class FilePatternVersion(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)

    id: UUID
    feed_id: UUID
    version: int
    created_at: datetime
    pattern: str | None
    decided_by: str
