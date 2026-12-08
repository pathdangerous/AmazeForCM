"""Phase 7.31b, T2 (plan docs/plans/phase-7.31b.md, assumptions 6 to 9): an SLA has a receiver ladder (us) and an optional sender
ladder (the provider); a level names users, contacts or both. Each side escalates level by level on its own; a contact with a
user id is told in-app, one without is recorded `external_pending` with its email and never delivered. A 7.31 configuration
behaves exactly as before. No model call.

Phase 7.39: each ladder is converted to events on one-member teams (failed -> load_failed and the other outcome events), so a
load held below the threshold is "exceptions over tolerance" in the subjects; a configuration written after 0059 in the 7.31
rows is converted by the migration's own function."""

from __future__ import annotations

import threading
from datetime import timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from core.domain.contacts import ContactInput
from core.domain.sla import SlaInput
from core.repositories.contacts import ContactRepository
from core.repositories.loads import LoadRepository
from core.repositories.tables import EscalationSendRow, MessageSendRow, ProposalLogEntry, SlaLevelRow
from core.repositories.teams import TeamRepository
from core.steps.sla import InvalidSla, set_sla, sla_of
from core.steps.sla_check import check_slas
from ports.identity.base import User
from ports.notify.inapp import InAppNotifier
from tests.configured import certified_load
from tests.conftest import fresh_schema, replay_ddl
from tests.test_sla_check import check, live_feed, told

EDEN, OLIVE = "dev-exceptions", "dev-operator"
BACKEND_USERS = ["dev-exceptions", "dev-operator", "dev-backend-team"]
TEAM = User(id="dev-backend-team", display_name="Blake", email="b@example.test", roles=["backend_team"])


def contacts(session) -> tuple[str, str]:
    """Pat at the vendor (no app user) and a vendor desk read in the app by Riley."""
    repo = ContactRepository(session)
    pat = repo.add_version(contact=ContactInput(name="Pat Provider", email="pat@vendor.example", organisation="Vendor",
                                                side="sender"), decided_by="dev-backend-team")
    desk = repo.add_version(contact=ContactInput(name="Vendor desk", email="desk@vendor.example", organisation="Vendor",
                                                 side="sender", user_id="dev-requester"), decided_by="dev-backend-team")
    return str(pat.contact_id), str(desk.contact_id)


def both_sides(pat: str, desk: str) -> dict:
    return {"failed": [{"level": 1, "minutes": 0, "recipients": [EDEN]}, {"level": 2, "minutes": 2, "recipients": [OLIVE]}],
            "sender": {"failed": [{"level": 1, "minutes": 0, "contacts": [pat]},
                                  {"level": 2, "minutes": 1, "contacts": [desk]}]}}


def sends(session, feed) -> list[tuple[str, int]]:
    return sorted((side, level) for side, level in session.execute(
        select(EscalationSendRow.side, EscalationSendRow.level).where(EscalationSendRow.feed_id == feed)))


def messages(session, feed) -> list[tuple[str, str | None, str | None]]:
    return sorted(((c, e, u) for c, e, u in session.execute(
        select(MessageSendRow.channel, MessageSendRow.email, MessageSendRow.user_id).where(MessageSendRow.feed_id == feed))),
        key=str)


def test_a_sender_ladder_sends_level_by_level_beside_the_receiver_ladder(db_session):
    pat, desk = contacts(db_session)
    feed, _ = live_feed(db_session, "syn_sla_sides", **both_sides(pat, desk))
    held = certified_load(db_session, feed, "held")
    moment = LoadRepository(db_session).get(held.id).finished_at
    before = db_session.scalar(select(func.count()).select_from(ProposalLogEntry))  # after the helper's own logged rows

    first = check(db_session, feed, moment + timedelta(seconds=1))
    assert (first.opened, first.sent) == (1, 2) and sends(db_session, feed) == [("receiver", 1), ("sender", 1)]
    assert told(db_session, EDEN, "SLA exceptions over tolerance level 1: syn_sla_sides") == 1
    assert messages(db_session, feed) == [("external_pending", "pat@vendor.example", None)]  # recorded, not delivered

    assert check(db_session, feed, moment + timedelta(minutes=1)).sent == 1  # the sender's level 2 comes first
    assert told(db_session, "dev-requester", "SLA exceptions over tolerance level 2 (provider side): syn_sla_sides") == 1
    assert ("inapp", None, "dev-requester") in messages(db_session, feed)
    assert check(db_session, feed, moment + timedelta(minutes=2)).sent == 1
    assert told(db_session, OLIVE, "SLA exceptions over tolerance level 2: syn_sla_sides") == 1
    assert check(db_session, feed, moment + timedelta(minutes=3)).sent == 0
    assert sends(db_session, feed) == [("receiver", 1), ("receiver", 2), ("sender", 1), ("sender", 2)]
    assert db_session.scalar(select(func.count()).select_from(ProposalLogEntry)) == before  # no model call

    # what the feed page's SLA panel shows: each send with its side, and the contacts' channel and email
    shown = sla_of(db_session, feed, now=moment + timedelta(minutes=3))
    (breach,) = shown.breaches
    sender_1 = next(s for s in breach.sends if (s.side, s.level) == ("sender", 1))
    assert [(c.name, c.channel, c.email) for c in sender_1.contacts] == [("Pat Provider", "external_pending",
                                                                          "pat@vendor.example")]
    assert breach.level == 2  # Monitoring's "open at level n" is the receiver side's, as in 7.31
    teams = TeamRepository(db_session)  # phase 7.39: each contact is a one-member team on the load_failed ladder
    assert [[str(c) for c in teams.current(r.team_id).contacts] for r in shown.current.event("load_failed").ladder
            if r.side == "sender"] == [[pat], [desk]]


def test_a_7_31_configuration_behaves_exactly_as_before(db_session):
    """Written as 0047 wrote it (no side, no contacts): receiver-only, the same sends and notices, no message_sends row."""
    feed, _ = live_feed(db_session, "syn_sla_old_shape")
    cfg = db_session.execute(text("INSERT INTO sla_configs (feed_id, version, decided_by) VALUES (:f, 1, 'dev-backend-team') "
                                  "RETURNING id"), {"f": feed}).scalar_one()
    for level, minutes, who in ((1, 0, EDEN), (2, 1, OLIVE)):
        db_session.execute(text("INSERT INTO sla_levels (feed_id, sla_config_id, event, level, minutes, recipients) "
                                "VALUES (:f, :c, 'failed', :l, :m, ARRAY[:r])"),
                           {"f": feed, "c": cfg, "l": level, "m": minutes, "r": who})
    # phase 7.39: migration 0059 converts every 7.31 configuration; this one is written after it, so convert it the same way
    db_session.execute(text("SELECT amaze_sla_convert_0059(:c, CAST('{}' AS jsonb), 'dev-backend-team')"), {"c": cfg})
    held = certified_load(db_session, feed, "held")
    moment = LoadRepository(db_session).get(held.id).finished_at
    assert (check(db_session, feed, moment).sent, check(db_session, feed, moment + timedelta(minutes=1)).sent) == (1, 1)
    assert sends(db_session, feed) == [("receiver", 1), ("receiver", 2)]
    assert told(db_session, EDEN, "SLA exceptions over tolerance level 1: syn_sla_old_shape") == 1
    assert told(db_session, OLIVE, "SLA exceptions over tolerance level 2: syn_sla_old_shape") == 1
    assert messages(db_session, feed) == []
    shown = sla_of(db_session, feed)
    ladder = shown.current.event("load_failed").ladder
    assert [TeamRepository(db_session).current(r.team_id).users for r in ladder if r.side == "receiver"] == [[EDEN], [OLIVE]]
    assert [r for r in ladder if r.side == "sender"] == []


def test_the_database_numbers_each_side_on_its_own_and_needs_existing_contacts(db_session):
    pat, _desk = contacts(db_session)
    feed, _ = live_feed(db_session, "syn_sla_side_guard")
    cfg = db_session.execute(text("INSERT INTO sla_configs (feed_id, version, decided_by) VALUES (:f, 1, 'x') RETURNING id"),
                             {"f": feed}).scalar_one()
    insert = ("INSERT INTO sla_levels (feed_id, sla_config_id, event, level, minutes, recipients, side, contacts) "
              "VALUES (:f, :c, 'failed', :l, :m, CAST(:r AS text[]), :s, CAST(:k AS uuid[]))")

    def level(l, m, side, r=(), k=()):
        db_session.execute(text(insert), {"f": feed, "c": cfg, "l": l, "m": m, "s": side, "r": list(r), "k": list(k)})

    def refused(match, fn):
        with pytest.raises(DBAPIError, match=match):
            with db_session.begin_nested():
                fn()

    level(1, 0, "receiver", r=[EDEN])
    level(1, 0, "sender", k=[pat])  # the same level number on the other side
    refused("not the next level", lambda: level(3, 5, "sender", k=[pat]))
    refused("at least one person", lambda: level(2, 5, "sender"))
    refused("a contact does not exist", lambda: level(2, 5, "sender", k=["00000000-0000-0000-0000-000000000001"]))
    level(2, 5, "sender", k=[pat])
    assert db_session.scalar(select(func.count()).select_from(SlaLevelRow).where(SlaLevelRow.feed_id == feed)) == 3


def test_the_input_checks_each_side_and_the_step_needs_existing_contacts(db_session):
    with pytest.raises(ValidationError, match="sender"):
        SlaInput.model_validate({"sender": {"failed": [{"level": 1, "minutes": 5, "contacts": []}]}})
    with pytest.raises(ValidationError, match="at least one recipient"):
        SlaInput.model_validate({"failed": [{"level": 1, "minutes": 0}]})
    feed, _ = live_feed(db_session, "syn_sla_side_step")
    unknown = SlaInput.model_validate({"sender": {"failed": [{"level": 1, "minutes": 0,
                                                              "contacts": ["00000000-0000-0000-0000-000000000002"]}]}})
    with pytest.raises(InvalidSla, match="Not a contact"):
        set_sla(db_session, feed_id=feed, sla=unknown, user=TEAM, known_users=BACKEND_USERS)
    pat, _ = contacts(db_session)
    saved = set_sla(db_session, feed_id=feed, user=TEAM, known_users=BACKEND_USERS,
                    sla=SlaInput.model_validate({"sender": {"failed": [{"level": 1, "minutes": 0, "contacts": [pat]}]}}))
    assert saved.sla.events_on() == ["wrong_format", "empty_file", "exceptions_over_tolerance", "load_failed"]
    (row,) = saved.sla.event("load_failed").ladder
    assert row.side == "sender" and [str(c) for c in TeamRepository(db_session).current(row.team_id).contacts] == [pat]


@pytest.fixture
def committed(test_database_url, offline_ddl):
    with fresh_schema(test_database_url, "sla_sides_race") as (engine, _url, _schema):
        replay_ddl(engine, offline_ddl)
        with Session(engine) as session:
            pat, desk = contacts(session)
            feed, _ = live_feed(session, "syn_sla_sides_race", **both_sides(pat, desk))
            held = certified_load(session, feed, "held")
            moment = LoadRepository(session).get(held.id).finished_at
            session.commit()
        yield engine, feed, moment


def test_two_checks_at_once_send_once_per_side_and_level(committed):
    engine, feed, moment = committed
    barrier, errors = threading.Barrier(2), []

    def one():
        try:
            barrier.wait(5)
            check_slas(lambda: Session(engine), now=moment + timedelta(minutes=5), notifier_for=InAppNotifier,
                       dropzone_root=None)
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=one) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert errors == []
    with Session(engine) as session:
        assert sends(session, feed) == [("receiver", 1), ("receiver", 2), ("sender", 1), ("sender", 2)]
        assert len(messages(session, feed)) == 2
        assert told(session, EDEN, "SLA exceptions over tolerance level 1") == 1
        assert told(session, "dev-requester", "SLA exceptions over tolerance level 2 (provider side)") == 1
