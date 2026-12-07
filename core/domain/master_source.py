"""A feed marked as a master source (phase 7.37a; migration 0055). MasterSourceInput is what a person sends: kind and provider
both set, or both empty (the feed is not a master source). MasterSourceVersion is a stored version."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, model_validator

MasterKind = Literal["security_master"]
MasterProvider = Literal["bloomberg", "refinitiv"]  # 7.37c (migration 0057): a second provider


class MasterSourceInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: MasterKind | None = None
    provider: MasterProvider | None = None

    @model_validator(mode="after")
    def _both_or_neither(self) -> MasterSourceInput:
        if (self.kind is None) != (self.provider is None):
            raise ValueError("kind and provider are both set, or both empty")
        return self


class MasterSourceVersion(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)

    id: UUID
    feed_id: UUID
    version: int
    created_at: datetime
    kind: str | None
    provider: str | None
    decided_by: str
