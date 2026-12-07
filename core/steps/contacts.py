"""Contacts (phase 7.31b, T1; plan docs/plans/phase-7.31b.md, assumptions 2 to 5). A person's setting, no model call: a change
is a new version of the contact (rule 7), the person and the moment are kept. The step flushes; the caller commits.

add_contact(...)    contact_saved (version 1).
edit_contact(...)   contact_saved (the next version); ContactNotFound (404) for an unknown contact.
list_contacts(...)  contacts_listed: the latest version of each contact.
InvalidContact (422, outcome unknown_user): a user id the Identity port does not know. The caller's role (backend team) is
checked by the API.
"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from sqlalchemy.orm import Session

from core.domain.contacts import Contact, ContactInput
from core.repositories.contacts import ContactRepository
from core.repositories.errors import RepositoryError
from core.steps.errors import StepInputError
from core.steps.result import StepResult
from ports.identity.base import Identity


class InvalidContact(StepInputError):
    """A contact the input cannot refuse by itself. `outcome` names the refusal."""

    outcome = "unknown_user"


class ContactNotFound(RepositoryError, LookupError):
    """No contact has this contact_id (404)."""


class ContactSaved(StepResult):
    outcome: Literal["contact_saved"] = "contact_saved"
    contact: Contact


class ContactsListed(StepResult):
    outcome: Literal["contacts_listed"] = "contacts_listed"
    contacts: list[Contact]
    users: list[str] = []  # who a contact's user id may name (set by the API from the Identity port)


def _known(contact: ContactInput, identity: Identity) -> None:
    if contact.user_id is not None and identity.get_user(contact.user_id) is None:
        raise InvalidContact(f"unknown_user: {contact.user_id} is not a user of the app")


def add_contact(session: Session, *, contact: ContactInput, user_id: str, identity: Identity) -> ContactSaved:
    _known(contact, identity)
    return ContactSaved(contact=ContactRepository(session).add_version(contact=contact, decided_by=user_id))


def edit_contact(session: Session, *, contact_id: UUID, contact: ContactInput, user_id: str,
                 identity: Identity) -> ContactSaved:
    contacts = ContactRepository(session)
    if contacts.current(contact_id) is None:
        raise ContactNotFound(f"No contact {contact_id}")
    _known(contact, identity)
    return ContactSaved(contact=contacts.add_version(contact=contact, decided_by=user_id, contact_id=contact_id))


def list_contacts(session: Session) -> ContactsListed:
    return ContactsListed(contacts=ContactRepository(session).list_current())
