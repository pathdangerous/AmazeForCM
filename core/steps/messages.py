"""One message to a contact or a stakeholder (phase 7.31b; plan docs/plans/phase-7.31b.md, assumptions 7, 9 and 16).

No message leaves the system. A user, or a contact with a user id, is told in-app (the Notifier); a contact without one is
recorded with channel `external_pending` and its email, and is never delivered (NOTIFY_PROVIDER stays inapp). The
message_sends row is written first, in the caller's transaction, so its unique keys stop a second send; then the person is told.
"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from sqlalchemy.orm import Session

from core.domain.contacts import Contact
from core.repositories.tables import MessageSendRow
from ports.notify.base import Notifier


def record_message(session: Session, notifier: Notifier, *, feed_id: UUID, subject: str, body: str, link: str | None,
                   reason: Literal["sla_escalation", "onboarding_summary"], contact: Contact | None = None,
                   user_id: str | None = None, escalation_send_id: UUID | None = None,
                   go_live_id: UUID | None = None) -> MessageSendRow:
    """To `contact` (its user, else external_pending) or to the user `user_id`. Flushes; the caller commits."""
    if contact is not None and contact.user_id is None:
        channel, email, user = "external_pending", contact.email, None
    else:
        channel, email, user = "inapp", None, (contact.user_id if contact is not None else user_id)
    row = MessageSendRow(feed_id=feed_id, reason=reason, escalation_send_id=escalation_send_id, go_live_id=go_live_id,
                         user_id=user, contact_id=contact.contact_id if contact is not None else None, channel=channel,
                         email=email, subject=subject, body=body, link=link)
    session.add(row)
    session.flush()
    if user is not None:
        notifier.notify(recipient=user, subject=subject, body=body, link=link)
    return row
