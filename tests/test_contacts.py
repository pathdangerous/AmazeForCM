"""Phase 7.31b, T1 (plan docs/plans/phase-7.31b.md, assumptions 2 to 5): contacts, append-only and versioned per contact. The
database needs each version to follow the one before and an email of the right shape; the step checks a contact's user id
against the Identity port; only the backend team adds or edits. No model call."""

from __future__ import annotations

from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from core.domain.contacts import ContactInput
from core.repositories.tables import ProposalLogEntry
from core.steps.contacts import ContactNotFound, InvalidContact, add_contact, edit_contact, list_contacts
from ports.config import Settings
from ports.identity.dev import DevIdentity
from tests.conftest import running_app

TEAM = {"X-Dev-User": "dev-backend-team"}
EDEN = {"X-Dev-User": "dev-exceptions"}
STEWARD = {"X-Dev-User": "dev-data-steward"}
PROVIDER = {"name": "Pat Provider", "email": "pat@vendor.example", "organisation": "Synthetic Vendor", "side": "sender"}
INSERT = ("INSERT INTO contacts (contact_id, version, name, email, organisation, side, decided_by) "
          "VALUES (:c, :v, 'Pat', :e, 'Vendor', 'sender', 'dev-backend-team')")
IDENTITY = DevIdentity()


def refused(session, match: str, sql: str, **params):
    with pytest.raises(DBAPIError, match=match):
        with session.begin_nested():
            session.execute(text(sql), params)


def test_the_database_needs_each_version_after_the_one_before(db_session):
    contact = uuid4()
    refused(db_session, "not the next version", INSERT, c=contact, v=2, e="pat@vendor.example")
    db_session.execute(text(INSERT), {"c": contact, "v": 1, "e": "pat@vendor.example"})
    refused(db_session, "not the next version", INSERT, c=contact, v=1, e="pat@vendor.example")
    refused(db_session, "not the next version", INSERT, c=contact, v=3, e="pat@vendor.example")
    db_session.execute(text(INSERT), {"c": contact, "v": 2, "e": "pat2@vendor.example"})
    refused(db_session, "append-only|refused", "UPDATE contacts SET name = 'x' WHERE contact_id = :c", c=contact)
    refused(db_session, "append-only|refused", "DELETE FROM contacts WHERE contact_id = :c", c=contact)


@pytest.mark.parametrize("email", ["pat", "pat@vendor", "pat @vendor.example", "@vendor.example", "pat@@vendor.example"])
def test_an_email_of_the_wrong_shape_is_refused_by_the_input_and_the_database(db_session, email):
    with pytest.raises(ValidationError):
        ContactInput.model_validate({**PROVIDER, "email": email})
    refused(db_session, "ck_contacts_email", INSERT, c=uuid4(), v=1, e=email)


def test_an_edit_is_the_next_version_of_the_same_contact(db_session):
    before = db_session.scalar(select(func.count()).select_from(ProposalLogEntry))
    first = add_contact(db_session, contact=ContactInput.model_validate(PROVIDER), user_id="dev-backend-team",
                        identity=IDENTITY).contact
    assert first.version == 1 and first.side == "sender" and first.user_id is None
    second = edit_contact(db_session, contact_id=first.contact_id, user_id="dev-backend-team", identity=IDENTITY,
                          contact=ContactInput.model_validate({**PROVIDER, "email": "pat.p@vendor.example"})).contact
    assert (second.contact_id, second.version, second.email) == (first.contact_id, 2, "pat.p@vendor.example")
    listed = list_contacts(db_session)
    assert [(c.contact_id, c.version) for c in listed.contacts] == [(first.contact_id, 2)]  # the latest version only
    assert db_session.scalar(select(func.count()).select_from(ProposalLogEntry)) == before  # no model call


def test_a_contact_with_a_user_id_must_name_an_existing_user(db_session):
    with pytest.raises(InvalidContact) as refused_input:
        add_contact(db_session, contact=ContactInput.model_validate({**PROVIDER, "user_id": "dev-nobody"}),
                    user_id="dev-backend-team", identity=IDENTITY)
    assert refused_input.value.outcome == "unknown_user"
    assert db_session.scalar(select(func.count()).select_from(text("contacts"))) == 0
    made = add_contact(db_session, contact=ContactInput.model_validate({**PROVIDER, "side": "receiver",
                                                                        "user_id": "dev-requester"}),
                       user_id="dev-backend-team", identity=IDENTITY).contact
    assert made.user_id == "dev-requester"


def test_editing_a_contact_that_does_not_exist_is_contact_not_found(db_session):
    with pytest.raises(ContactNotFound):
        edit_contact(db_session, contact_id=uuid4(), contact=ContactInput.model_validate(PROVIDER),
                     user_id="dev-backend-team", identity=IDENTITY)


@pytest.fixture
async def client(db_session, migrated_engine):
    async with running_app(engine=migrated_engine, settings=Settings(_env_file=None), session=db_session) as c:
        yield c


@pytest.mark.anyio
async def test_the_backend_team_adds_and_edits_and_every_backend_role_lists(client):
    added = await client.post("/api/amaze/contacts", json=PROVIDER, headers=TEAM)
    assert added.status_code == 200 and added.json()["outcome"] == "contact_saved", added.text
    contact_id = added.json()["contact"]["contact_id"]
    edited = await client.post(f"/api/amaze/contacts/{contact_id}", json={**PROVIDER, "name": "Pat P."}, headers=TEAM)
    assert edited.status_code == 200 and edited.json()["contact"]["version"] == 2, edited.text
    listed = await client.get("/api/amaze/contacts", headers=STEWARD)
    assert listed.json()["outcome"] == "contacts_listed"
    assert [(c["name"], c["version"]) for c in listed.json()["contacts"]] == [("Pat P.", 2)]
    assert "dev-requester" in listed.json()["users"]  # who a contact's user id may name


@pytest.mark.anyio
async def test_another_role_may_not_add_and_bad_input_is_422(client):
    assert (await client.post("/api/amaze/contacts", json=PROVIDER, headers=EDEN)).status_code == 403
    assert (await client.post("/api/amaze/contacts", json={**PROVIDER, "email": "nope"}, headers=TEAM)).status_code == 422
    unknown = await client.post("/api/amaze/contacts", json={**PROVIDER, "user_id": "dev-nobody"}, headers=TEAM)
    assert unknown.status_code == 422 and "unknown_user" in unknown.text
    missing = await client.post(f"/api/amaze/contacts/{uuid4()}", json=PROVIDER, headers=TEAM)
    assert missing.status_code == 404
