"""ContactRepository: contacts, one row per version (phase 7.31b, migration 0053). Append-only; the database checks the version
and the email. Repositories flush but never commit; the caller owns the transaction. Two edits of one contact at once: the
second insert of the same version fails on the unique key (a 409 by the API's transaction)."""

from __future__ import annotations

from collections.abc import Iterable
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.domain.contacts import Contact, ContactInput
from core.repositories.tables import ContactRow


class ContactRepository:
    def __init__(self, session: Session):
        self._session = session

    def add_version(self, *, contact: ContactInput, decided_by: str, contact_id: UUID | None = None) -> Contact:
        """A new contact (contact_id None: version 1) or the next version of one."""
        latest = self.current(contact_id) if contact_id is not None else None
        row = ContactRow(contact_id=contact_id or uuid4(), version=(latest.version if latest else 0) + 1,
                         decided_by=decided_by, **contact.model_dump())
        self._session.add(row)
        self._session.flush()
        self._session.refresh(row)  # created_at is the database's clock
        return Contact.model_validate(row)

    def current(self, contact_id: UUID) -> Contact | None:
        row = self._session.scalars(select(ContactRow).where(ContactRow.contact_id == contact_id)
                                    .order_by(ContactRow.version.desc()).limit(1)).first()
        return None if row is None else Contact.model_validate(row)

    def list_current(self) -> list[Contact]:
        """The latest version of every contact, by name."""
        latest = (select(ContactRow.contact_id, func.max(ContactRow.version).label("version"))
                  .group_by(ContactRow.contact_id).subquery())
        rows = self._session.scalars(select(ContactRow).join(
            latest, (ContactRow.contact_id == latest.c.contact_id) & (ContactRow.version == latest.c.version))).all()
        return sorted((Contact.model_validate(r) for r in rows), key=lambda c: (c.name.lower(), str(c.contact_id)))

    def current_of(self, contact_ids: Iterable[UUID]) -> dict[UUID, Contact]:
        wanted = set(contact_ids)
        return {c.contact_id: c for c in self.list_current() if c.contact_id in wanted} if wanted else {}
