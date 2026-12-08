"""Phase 7.39, T1 (plan docs/plans/phase-7.39.md, assumptions 7 and 17): teams, versioned master data (migration 0059). The
database needs each version to follow the one before, a group email of the right shape, at least one member and every contact
member to exist; the step checks each user member against the Identity port and that the name is not taken; only the backend
team adds or edits; an edit is version + 1. `python -m core.seed --demo` seeds the five demo teams once. No model call."""

from __future__ import annotations

from contextlib import nullcontext
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from core.domain.contacts import ContactInput
from core.domain.teams import TeamInput
from core.repositories.contacts import ContactRepository
from core.repositories.tables import ProposalLogEntry
from core.seed import DEMO_TEAMS, main, seed_demo_teams, seed_glossary
from core.steps.teams import InvalidTeam, TeamNotFound, add_team, edit_team, list_teams
from ports.config import Settings
from ports.identity.dev import DevIdentity
from tests.conftest import running_app

TEAM = {"X-Dev-User": "dev-backend-team"}
EDEN = {"X-Dev-User": "dev-exceptions"}
STEWARD = {"X-Dev-User": "dev-data-steward"}
IDENTITY = DevIdentity()
L1 = {"name": "IT Operations L1", "side": "receiver", "group_email": "it-ops-l1@amaze.example", "on_call": "+44 7700 900101",
      "users": ["dev-exceptions"], "contacts": []}
INSERT = ("INSERT INTO teams (team_id, version, name, side, group_email, users, contacts, decided_by) "
          "VALUES (:t, :v, 'Team', 'receiver', :e, CAST(:u AS text[]), CAST(:c AS uuid[]), 'dev-backend-team')")


def refused(session, match: str, sql: str, **params):
    with pytest.raises(DBAPIError, match=match):
        with session.begin_nested():
            session.execute(text(sql), params)


def row(session, team, version, *, email=None, users=("dev-exceptions",), contacts=()):
    session.execute(text(INSERT), {"t": team, "v": version, "e": email, "u": list(users), "c": [str(c) for c in contacts]})


def test_the_database_needs_each_version_after_the_one_before_and_is_append_only(db_session):
    team = uuid4()
    refused(db_session, "not the next version", INSERT, t=team, v=2, e=None, u=["dev-exceptions"], c=[])
    row(db_session, team, 1)
    refused(db_session, "not the next version", INSERT, t=team, v=1, e=None, u=["dev-exceptions"], c=[])
    refused(db_session, "not the next version", INSERT, t=team, v=3, e=None, u=["dev-exceptions"], c=[])
    row(db_session, team, 2)
    refused(db_session, "append-only|refused", "UPDATE teams SET name = 'x' WHERE team_id = :t", t=team)
    refused(db_session, "append-only|refused", "DELETE FROM teams WHERE team_id = :t", t=team)


@pytest.mark.parametrize("email", ["ops", "ops@amaze", "ops @amaze.example", "@amaze.example", "ops@@amaze.example"])
def test_a_group_email_of_the_wrong_shape_is_refused_by_the_input_and_the_database(db_session, email):
    with pytest.raises(ValidationError):
        TeamInput.model_validate({**L1, "group_email": email})
    refused(db_session, "ck_teams_group_email", INSERT, t=uuid4(), v=1, e=email, u=["dev-exceptions"], c=[])


def test_a_member_must_exist(db_session):
    refused(db_session, "ck_teams_members", INSERT, t=uuid4(), v=1, e=None, u=[], c=[])
    refused(db_session, "a contact does not exist", INSERT, t=uuid4(), v=1, e=None, u=[], c=[str(uuid4())])
    refused(db_session, "a user is blank", INSERT, t=uuid4(), v=1, e=None, u=[" "], c=[])
    with pytest.raises(ValidationError, match="at least one member"):
        TeamInput.model_validate({**L1, "users": []})
    with pytest.raises(InvalidTeam, match="dev-nobody") as unknown:
        add_team(db_session, team=TeamInput.model_validate({**L1, "users": ["dev-nobody"]}), user_id="dev-backend-team",
                 identity=IDENTITY)
    assert unknown.value.outcome == "invalid_team"
    with pytest.raises(InvalidTeam, match="Not a contact"):
        add_team(db_session, team=TeamInput.model_validate({**L1, "users": [], "contacts": [str(uuid4())]}),
                 user_id="dev-backend-team", identity=IDENTITY)
    assert db_session.scalar(select(func.count()).select_from(text("teams"))) == 0
    pat = ContactRepository(db_session).add_version(contact=ContactInput(
        name="Pat Provider", email="pat@vendor.example", organisation="Synthetic Vendor", side="sender"), decided_by="x")
    made = add_team(db_session, team=TeamInput.model_validate({**L1, "name": "Provider Support", "side": "sender",
                                                                "users": [], "contacts": [str(pat.contact_id)]}),
                    user_id="dev-backend-team", identity=IDENTITY).team
    assert made.contacts == [pat.contact_id] and made.side == "sender"


def test_an_edit_is_the_next_version_of_the_same_team_and_a_name_is_taken_once(db_session):
    before = db_session.scalar(select(func.count()).select_from(ProposalLogEntry))
    first = add_team(db_session, team=TeamInput.model_validate(L1), user_id="dev-backend-team", identity=IDENTITY).team
    assert (first.version, first.on_call, first.users) == (1, "+44 7700 900101", ["dev-exceptions"])
    second = edit_team(db_session, team_id=first.team_id, user_id="dev-backend-team", identity=IDENTITY,
                       team=TeamInput.model_validate({**L1, "users": ["dev-exceptions", "dev-operator"]})).team
    assert (second.team_id, second.version, second.users) == (first.team_id, 2, ["dev-exceptions", "dev-operator"])
    assert [(t.team_id, t.version) for t in list_teams(db_session).teams] == [(first.team_id, 2)]  # the latest only
    with pytest.raises(InvalidTeam, match="already a team"):
        add_team(db_session, team=TeamInput.model_validate({**L1, "name": "it operations l1"}), user_id="dev-backend-team",
                 identity=IDENTITY)
    with pytest.raises(TeamNotFound):
        edit_team(db_session, team_id=uuid4(), team=TeamInput.model_validate(L1), user_id="dev-backend-team",
                  identity=IDENTITY)
    assert db_session.scalar(select(func.count()).select_from(ProposalLogEntry)) == before  # no model call


def test_the_demo_teams_are_seeded_once(db_session, monkeypatch, capsys):
    assert [t["name"] for t in DEMO_TEAMS] == ["IT Operations L1", "Operations Head", "Equities Business", "Provider Support",
                                               "Provider Management"]
    assert seed_demo_teams(db_session) == (5, 0)
    assert seed_demo_teams(db_session) == (0, 5)
    teams = {t.name: t for t in list_teams(db_session).teams}
    assert teams["IT Operations L1"].users == ["dev-exceptions"] and teams["Operations Head"].users == ["dev-operator"]
    assert teams["Equities Business"].users == ["dev-requester"]
    contacts = ContactRepository(db_session).current_of([*teams["Provider Support"].contacts,
                                                         *teams["Provider Management"].contacts])
    assert {(c.name, c.organisation, c.side, c.user_id) for c in contacts.values()} == {
        ("Sam Support", "Synthetic Vendor", "sender", None), ("Morgan Manager", "Synthetic Vendor", "sender", None)}
    assert {teams["Provider Support"].side, teams["Provider Management"].side} == {"sender"}
    monkeypatch.setattr("ports.db.get_sessionmaker", lambda: (lambda: nullcontext(db_session)))
    seed_glossary(db_session)
    main(["--demo"])
    assert capsys.readouterr().out.strip().splitlines() == ["demo seed: 3 inserted, 0 already present",
                                                            "demo teams: 0 inserted, 5 already present"]


@pytest.fixture
async def client(db_session, migrated_engine):
    async with running_app(engine=migrated_engine, settings=Settings(_env_file=None), session=db_session) as c:
        yield c


@pytest.mark.anyio
async def test_the_backend_team_adds_and_edits_and_every_backend_role_lists(client):
    added = await client.post("/api/amaze/teams", json=L1, headers=TEAM)
    assert added.status_code == 200 and added.json()["outcome"] == "team_saved", added.text
    team_id = added.json()["team"]["team_id"]
    edited = await client.post(f"/api/amaze/teams/{team_id}", json={**L1, "on_call": "+44 7700 900199"}, headers=TEAM)
    assert edited.status_code == 200 and edited.json()["team"]["version"] == 2, edited.text
    listed = await client.get("/api/amaze/teams", headers=STEWARD)
    assert listed.json()["outcome"] == "teams_listed"
    assert [(t["name"], t["version"], t["on_call"]) for t in listed.json()["teams"]] == [("IT Operations L1", 2,
                                                                                         "+44 7700 900199")]
    assert "dev-requester" in listed.json()["users"] and listed.json()["contacts"] == []


@pytest.mark.anyio
async def test_another_role_may_not_add_and_bad_input_is_422(client):
    assert (await client.post("/api/amaze/teams", json=L1, headers=EDEN)).status_code == 403
    assert (await client.post("/api/amaze/teams", json={**L1, "group_email": "nope"}, headers=TEAM)).status_code == 422
    unknown = await client.post("/api/amaze/teams", json={**L1, "users": ["dev-nobody"]}, headers=TEAM)
    assert unknown.status_code == 422 and "invalid_team" in unknown.text
    assert (await client.post(f"/api/amaze/teams/{uuid4()}", json=L1, headers=TEAM)).status_code == 404
