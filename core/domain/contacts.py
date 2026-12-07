"""A contact (phase 7.31b; migration 0053): a person an escalation or an onboarding summary may reach, ours (receiver) or the
provider's (sender). A person's setting, never a proposal; versioned per contact (contact_id stable), append-only.

ContactInput is what a person enters; its email check is the database's own (ck_contacts_email). Contact is a stored version.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator

Side = Literal["receiver", "sender"]
SIDES: tuple[Side, ...] = ("receiver", "sender")
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")  # the same shape as ck_contacts_email
Text200 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class ContactInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: Text200
    email: Annotated[str, StringConstraints(strip_whitespace=True, max_length=320)]
    organisation: Text200
    side: Side
    user_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] | None = None

    @field_validator("email")
    @classmethod
    def _email_shape(cls, value: str) -> str:
        if not EMAIL.fullmatch(value):
            raise ValueError(f"{value!r} is not an email address (name@domain.example)")
        return value


class Contact(ContactInput):
    model_config = ConfigDict(extra="forbid", frozen=True, from_attributes=True)

    id: UUID
    contact_id: UUID
    version: int
    created_at: datetime
    decided_by: str

    def label(self) -> str:
        return f"{self.name} ({self.organisation})"
