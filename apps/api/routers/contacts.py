"""Phase 7.31b, T1: contacts (plan docs/plans/phase-7.31b.md, assumptions 2 to 5). No model call.

GET  /api/amaze/contacts                 any backend role: contacts_listed (the latest version of each) and the app's users.
POST /api/amaze/contacts                 the backend team: contact_saved (version 1); 422 for a bad email or unknown_user.
POST /api/amaze/contacts/{contact_id}    the backend team: contact_saved (the next version); 404 contact_not_found.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from apps.api.deps import backend_team_user, backend_user, get_db_session, get_identity_port
from apps.api.transactions import in_transaction, read
from core.domain.contacts import ContactInput
from core.steps.contacts import ContactSaved, ContactsListed, add_contact, edit_contact, list_contacts
from ports.identity import Identity
from ports.identity.base import User

router = APIRouter(prefix="/api/amaze", tags=["contacts"], dependencies=[Depends(backend_user)])
DbSession = Annotated[Session, Depends(get_db_session)]
IdentityPort = Annotated[Identity, Depends(get_identity_port)]


@router.get("/contacts", response_model=ContactsListed)
def get_contacts(session: DbSession, identity: IdentityPort):
    listed = read(session, lambda: list_contacts(session))
    return listed.model_copy(update={"users": [u.id for u in identity.list_users()]})


@router.post("/contacts", response_model=ContactSaved)
def post_contact(body: ContactInput, session: DbSession, identity: IdentityPort,
                 user: Annotated[User, Depends(backend_team_user)]):
    return in_transaction(session, lambda: add_contact(session, contact=body, user_id=user.id, identity=identity))


@router.post("/contacts/{contact_id}", response_model=ContactSaved)
def post_contact_version(contact_id: UUID, body: ContactInput, session: DbSession, identity: IdentityPort,
                         user: Annotated[User, Depends(backend_team_user)]):
    return in_transaction(session, lambda: edit_contact(session, contact_id=contact_id, contact=body, user_id=user.id,
                                                        identity=identity))
