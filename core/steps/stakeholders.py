"""A feed's stakeholders and the onboarding summary they get (phase 7.31b, T3 and T4; plan docs/plans/phase-7.31b.md,
assumptions 15 to 17). No model call.

Stakeholders are the people a feed is for: users of the app (a requester too) and contacts. A person's setting, versioned per
feed and append-only (rule 7); set by the backend team (the API checks the role). The feed row is locked first.

set_stakeholders(...)  stakeholders_saved (a new version; an empty one clears them). InvalidStakeholders (422): unknown_user (not
                       a user of the Identity port) or unknown_contact (the database refuses it too).
stakeholders_of(...)   stakeholders_shown (the version in force, every version, the summaries sent) or stakeholders_not_set.
tell_stakeholders(...) called by decide_go_live() when it approves, in its transaction: each current stakeholder gets the
                       completion report's summary and a link to the feed, once per go-live (message_sends' unique keys).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.domain.contacts import Contact
from core.repositories.contacts import ContactRepository
from core.repositories.feeds import FeedRepository
from core.repositories.tables import FeedStakeholdersRow, MessageSendRow
from core.steps.errors import StepInputError
from core.steps.messages import record_message
from core.steps.result import StepResult
from ports.identity.base import Identity, User
from ports.notify.base import Notifier


class InvalidStakeholders(StepInputError):
    """A list the input cannot refuse by itself. `outcome` names the refusal."""

    def __init__(self, outcome: str, message: str):
        super().__init__(f"{outcome}: {message}")
        self.outcome = outcome


class StakeholdersInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    users: Annotated[list[Annotated[str, Field(min_length=1)]], Field(max_length=50)] = []
    contacts: Annotated[list[UUID], Field(max_length=50)] = []


class FeedStakeholders(BaseModel):
    model_config = ConfigDict(frozen=True, from_attributes=True)

    id: UUID
    feed_id: UUID
    version: int
    users: list[str]
    contacts: list[UUID]
    decided_by: str
    created_at: datetime


class SummarySent(BaseModel):
    """One onboarding summary that went out (or was recorded for an external contact)."""

    model_config = ConfigDict(frozen=True)

    go_live_id: UUID
    channel: Literal["inapp", "external_pending"]
    user_id: str | None
    contact_id: UUID | None
    email: str | None
    sent_at: datetime


class StakeholdersSaved(StepResult):
    outcome: Literal["stakeholders_saved"] = "stakeholders_saved"
    stakeholders: FeedStakeholders


class StakeholdersShown(StepResult):
    outcome: Literal["stakeholders_shown"] = "stakeholders_shown"
    feed_id: UUID
    current: FeedStakeholders
    versions: list[FeedStakeholders]
    sent: list[SummarySent]  # newest first
    contacts: list[Contact] = []  # every contact's latest version (who a stakeholder may be)
    users: list[str] = []  # set by the API from the Identity port


class StakeholdersNotSet(StepResult):
    outcome: Literal["stakeholders_not_set"] = "stakeholders_not_set"
    feed_id: UUID
    contacts: list[Contact] = []
    users: list[str] = []


StakeholdersResult = Annotated[StakeholdersShown | StakeholdersNotSet, Field(discriminator="outcome")]


def _versions(session: Session, feed_id: UUID) -> list[FeedStakeholders]:
    rows = session.scalars(select(FeedStakeholdersRow).where(FeedStakeholdersRow.feed_id == feed_id)
                           .order_by(FeedStakeholdersRow.version))
    return [FeedStakeholders.model_validate(r) for r in rows]


def current_stakeholders(session: Session, feed_id: UUID) -> FeedStakeholders | None:
    found = _versions(session, feed_id)
    return found[-1] if found else None


def set_stakeholders(session: Session, *, feed_id: UUID, users: Sequence[str], contacts: Sequence[UUID], user: User,
                     identity: Identity) -> StakeholdersSaved:
    """FeedNotFound for an unknown feed."""
    FeedRepository(session).lock(feed_id)
    users, contacts = list(dict.fromkeys(users)), list(dict.fromkeys(contacts))
    unknown = [u for u in users if identity.get_user(u) is None]
    if unknown:
        raise InvalidStakeholders("unknown_user", f"not a user of the app: {', '.join(unknown)}")
    missing = [str(c) for c in contacts if c not in ContactRepository(session).current_of(contacts)]
    if missing:
        raise InvalidStakeholders("unknown_contact", f"not a contact: {', '.join(missing)}")
    latest = current_stakeholders(session, feed_id)
    row = FeedStakeholdersRow(feed_id=feed_id, version=(latest.version if latest else 0) + 1, users=users,
                              contacts=contacts, decided_by=user.id)
    session.add(row)
    session.flush()
    session.refresh(row)
    return StakeholdersSaved(stakeholders=FeedStakeholders.model_validate(row))


def stakeholders_of(session: Session, feed_id: UUID) -> StakeholdersShown | StakeholdersNotSet:
    """Read only. FeedNotFound for an unknown feed."""
    FeedRepository(session).get(feed_id)
    contacts = ContactRepository(session).list_current()
    versions = _versions(session, feed_id)
    if not versions:
        return StakeholdersNotSet(feed_id=feed_id, contacts=contacts)
    rows = session.scalars(select(MessageSendRow).where(MessageSendRow.feed_id == feed_id,
                                                        MessageSendRow.reason == "onboarding_summary")
                           .order_by(MessageSendRow.created_at.desc(), MessageSendRow.id))
    sent = [SummarySent(go_live_id=m.go_live_id, channel=m.channel, user_id=m.user_id, contact_id=m.contact_id,
                        email=m.email, sent_at=m.created_at) for m in rows]
    return StakeholdersShown(feed_id=feed_id, current=versions[-1], versions=versions, sent=sent, contacts=contacts)


def tell_stakeholders(session: Session, *, feed_id: UUID, feed_code: str, go_live_id: UUID, summary: Sequence[str],
                      notifier: Notifier) -> int:
    """The onboarding summary to each current stakeholder; returns how many were told or recorded. Flushes."""
    current = current_stakeholders(session, feed_id)
    if current is None:
        return 0
    link = f"#/feed/{feed_id}"
    subject = f"Onboarded: {feed_code}"
    body = f"{feed_code} is onboarded and goes live. {' '.join(summary)} Open the feed: {link}"
    contacts = ContactRepository(session).current_of(current.contacts)
    for person in current.users:
        record_message(session, notifier, feed_id=feed_id, subject=subject, body=body, link=link,
                       reason="onboarding_summary", user_id=person, go_live_id=go_live_id)
    for contact_id in current.contacts:
        record_message(session, notifier, feed_id=feed_id, subject=subject, body=body, link=link,
                       reason="onboarding_summary", contact=contacts[contact_id], go_live_id=go_live_id)
    return len(current.users) + len(current.contacts)
