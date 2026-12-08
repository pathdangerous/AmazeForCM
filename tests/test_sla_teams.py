"""Phase 7.39, T3 (plan docs/plans/phase-7.39.md, assumptions 5 to 11, 15 and 16): an SLA is configured on teams. Each event
has a ladder of rows (level, after, side, team, channels, impact); the input and the database refuse a ladder that does not
fit; a level sent records what each team got on each channel (in-app sent, email and sms recorded not_sent with the team's
group email or on-call number); a 7.31 body is still accepted and converted by the migration's own function; an old breach
keeps escalating on its converted ladder and is never doubled. `now` is injected; no model call."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from core.domain.schedule import ScheduleInput
from core.domain.sla import SlaInput, SlaTableInput
from core.domain.teams import TeamInput
from core.engine.scheduling import JobSettings, job_definition
from core.repositories.feeds import FeedRepository
from core.repositories.schedules import FeedScheduleRepository
from core.repositories.sla import SlaRepository
from core.repositories.tables import (EscalationSendRow, EscalationTeamSendRow, ProposalLogEntry, SlaBreachRow, TeamRow)
from core.repositories.teams import TeamRepository
from core.steps.deliveries import record_missing_alerts
from core.steps.sla import InvalidSla, set_sla, sla_of
from ports.config import Settings
from ports.notify.inapp import InAppNotifier, NotificationRow
from tests.configured import certified_load
from tests.conftest import dev_user_for, running_app
from tests.test_sla_check import GRACE, NOW, check, live_feed, next_due

KNOWN = ("dev-exceptions", "dev-operator", "dev-backend-team")
NAMES = {"dev-exceptions": "Eden Exceptions", "dev-operator": "Olive Operator"}
IMPACT = "The equities desk cannot price the morning book."
LEGACY = {"late": [{"level": 1, "minutes": 0, "recipients": ["dev-exceptions"]},
                   {"level": 2, "minutes": 30, "recipients": ["dev-operator"]}],
          "failed": [{"level": 1, "minutes": 0, "recipients": ["dev-exceptions"]}],
          "running_long": [{"level": 1, "minutes": 0, "recipients": ["dev-operator"]}], "running_long_minutes": 45}


def team(session, name, *, users=("dev-exceptions",), email=None, on_call=None, side="receiver"):
    return TeamRepository(session).add_version(team=TeamInput(name=name, side=side, users=list(users), group_email=email,
                                                              on_call=on_call), decided_by="dev-backend-team")


def row(level, after, team_id, *, channels=("in_app",), impact=None, side="receiver"):
    return {"level": level, "after": after, "side": side, "team_id": str(team_id), "channels": list(channels), "impact": impact}


def body(*events):
    return {"events": [{"event": e, "sla_minutes": m, "ladder": ladder} for e, m, ladder in events]}


def save(session, feed, data, who="backend_team"):
    sla = SlaTableInput.model_validate(data) if "events" in data else SlaInput.model_validate(data)
    return set_sla(session, feed_id=feed, sla=sla, user=dev_user_for(who), known_users=KNOWN, names=NAMES)


@pytest.fixture
def feed(db_session):
    return FeedRepository(db_session).create_candidate(code="syn_sla_teams", name="SLA teams").id


# ---------------------------------------------------------------- the input and the database


@pytest.mark.parametrize(("ladder", "words"), [
    (lambda t: [row(1, 5, t)], "level 1 is at 0"),
    (lambda t: [row(1, 0, t), row(3, 30, t, impact="x")], "no gap"),
    (lambda t: [row(1, 0, t), row(2, 0, t, impact="x")], "more minutes"),
    (lambda t: [row(1, 0, t), row(2, 30, t)], "business impact"),
    (lambda t: [row(1, 0, t, channels=[])], "channel"),
    (lambda t: [row(1, 0, t, channels=["in_app", "in_app"])], "channel"),
    (lambda t: [], "add level 1"),
])
def test_a_ladder_that_does_not_fit_is_refused_by_the_input(ladder, words):
    from uuid import uuid4

    with pytest.raises(ValidationError, match=words):
        SlaTableInput.model_validate(body(("load_failed", None, ladder(uuid4()))))


def test_running_long_needs_its_minutes_and_no_other_event_has_any():
    from uuid import uuid4

    t = uuid4()
    with pytest.raises(ValidationError, match="minutes"):
        SlaTableInput.model_validate(body(("running_long", None, [row(1, 0, t)])))
    with pytest.raises(ValidationError, match="no SLA minutes"):
        SlaTableInput.model_validate(body(("load_failed", 30, [row(1, 0, t)])))


def test_the_database_guards_the_ladder(db_session, feed):
    t = team(db_session, "Guard desk")
    saved = save(db_session, feed, body(("load_failed", None, [row(1, 0, t.team_id)])))
    config = saved.sla.id
    insert = ("INSERT INTO sla_ladder_steps (feed_id, sla_config_id, event, side, level, after_minutes, team_id, channels, impact) "
              "VALUES (:f, :c, :e, 'receiver', :l, :a, :t, CAST(:ch AS text[]), :i)")

    def refused(match, **p):
        with pytest.raises(DBAPIError, match=match):
            with db_session.begin_nested():
                db_session.execute(text(insert), {"f": feed, "c": config, "e": "load_failed", "l": 2, "a": 30, "t": t.team_id,
                                                  "ch": ["in_app"], "i": "x", **p})

    refused("not an event of this SLA version", e="empty_file")
    refused("ck_sla_ladder_steps_impact", i=None)
    refused("more minutes", a=0)
    refused("not the next level", l=3)
    refused("does not exist", t="00000000-0000-4000-8000-000000000999")
    refused("channel", ch=["in_app", "in_app"])
    refused("ck_sla_ladder_steps_channels", ch=["fax"])
    second = save(db_session, feed, body(("load_failed", None, [row(1, 0, t.team_id)])))
    assert second.sla.version == 2
    refused("latest SLA version")  # rows go on the latest version only
    with pytest.raises(DBAPIError, match="append-only|refused"):
        with db_session.begin_nested():
            db_session.execute(text("DELETE FROM sla_ladder_steps WHERE feed_id = :f"), {"f": feed})


def test_the_step_refuses_an_unknown_team_and_a_channel_the_team_cannot_take(db_session, feed):
    from uuid import uuid4

    bare = team(db_session, "Bare desk")
    with pytest.raises(InvalidSla, match="Not a team"):
        save(db_session, feed, body(("load_failed", None, [row(1, 0, uuid4())])))
    with pytest.raises(InvalidSla, match="Bare desk has no group email"):
        save(db_session, feed, body(("load_failed", None, [row(1, 0, bare.team_id, channels=["in_app", "email"])])))
    with pytest.raises(InvalidSla, match="Bare desk has no on-call number"):
        save(db_session, feed, body(("load_failed", None, [row(1, 0, bare.team_id, channels=["sms"])])))
    assert isinstance(sla_of(db_session, feed).outcome, str) and sla_of(db_session, feed).outcome == "sla_not_set"


def test_a_one_time_feed_has_no_waiting_for_file_or_upstream_delayed(db_session, feed):
    FeedScheduleRepository(db_session).add_version(feed_id=feed, schedule=ScheduleInput(kind="one_time"),
                                                   decided_by="dev-backend-team")
    t = team(db_session, "One-time desk")
    for event in ("waiting_for_file", "upstream_delayed"):
        with pytest.raises(InvalidSla, match="one-time"):
            save(db_session, feed, body((event, None, [row(1, 0, t.team_id)])))
    assert save(db_session, feed, body(("load_failed", None, [row(1, 0, t.team_id)]))).sla.version == 1


# ---------------------------------------------------------------- the 7.31 body, converted by the database's own function


def test_a_7_31_body_is_converted_to_events_on_one_member_teams(db_session, feed):
    before = db_session.scalar(select(func.count()).select_from(ProposalLogEntry))
    config = save(db_session, feed, LEGACY).sla
    assert config.events_on() == ["waiting_for_file", "upstream_delayed", "running_long", "wrong_format", "empty_file",
                                  "exceptions_over_tolerance", "load_failed"]
    assert config.event("running_long").sla_minutes == 45
    names = {t.team_id: t.name for t in TeamRepository(db_session).list_current()}
    wait = config.event("waiting_for_file")
    assert [(r.level, r.after, names[r.team_id], r.channels, r.impact) for r in wait.ladder] == [
        (1, 0, "Eden Exceptions", ["in_app"], None),
        (2, 30, "Olive Operator", ["in_app"], "Converted from the 7.31 ladder: impact not stated yet.")]
    assert [names[r.team_id] for r in config.event("empty_file").ladder] == ["Eden Exceptions"]
    teams = db_session.scalar(select(func.count()).select_from(TeamRow))
    save(db_session, feed, LEGACY)  # a second save reuses the one-member teams
    assert db_session.scalar(select(func.count()).select_from(TeamRow)) == teams
    assert db_session.scalar(select(func.count()).select_from(ProposalLogEntry)) == before  # no model call


# ---------------------------------------------------------------- sends record team, channel and impact


def test_a_level_sent_records_each_team_and_channel_and_tells_each_user_once(db_session):
    l1 = team(db_session, "IT Operations L1", users=("dev-exceptions",), email="it-ops-l1@amaze.example",
              on_call="+44 7700 900101")
    head = team(db_session, "Operations Head", users=("dev-operator", "dev-exceptions"), email="ops-head@amaze.example")
    feed, _ = live_feed(db_session, "syn_sla_team_sends", live_at=NOW)
    save(db_session, feed, body(("waiting_for_file", None, [
        row(1, 0, l1.team_id, channels=["in_app", "email", "sms"]),
        row(2, 30, l1.team_id, channels=["in_app"], impact=IMPACT),
        row(2, 30, head.team_id, channels=["in_app", "email"], impact=IMPACT)])))
    due = next_due()
    assert check(db_session, feed, due + GRACE).sent == 1
    assert check(db_session, feed, due + GRACE + timedelta(minutes=30)).sent == 1
    sends = {s.level: s for s in db_session.scalars(select(EscalationSendRow).where(EscalationSendRow.feed_id == feed))}
    assert sends[1].teams == [l1.team_id] and sends[1].recipients == ["dev-exceptions"]
    assert set(sends[2].teams) == {l1.team_id, head.team_id} and sorted(sends[2].recipients) == ["dev-exceptions", "dev-operator"]
    got = db_session.execute(select(EscalationTeamSendRow.team_id, EscalationTeamSendRow.channel, EscalationTeamSendRow.status,
                                    EscalationTeamSendRow.address, EscalationTeamSendRow.impact, EscalationTeamSendRow.users,
                                    EscalationTeamSendRow.escalation_send_id)
                             .where(EscalationTeamSendRow.feed_id == feed)).all()
    level1 = sorted((r.channel, r.status, r.address, r.users) for r in got if r.escalation_send_id == sends[1].id)
    assert level1 == [("email", "not_sent", "it-ops-l1@amaze.example", []), ("in_app", "sent", None, ["dev-exceptions"]),
                      ("sms", "not_sent", "+44 7700 900101", [])]
    level2 = sorted((r.team_id == head.team_id, r.channel, r.status, r.impact) for r in got if r.escalation_send_id == sends[2].id)
    assert level2 == [(False, "in_app", "sent", IMPACT), (True, "email", "not_sent", IMPACT), (True, "in_app", "sent", IMPACT)]
    told = db_session.scalar(select(func.count()).select_from(NotificationRow).where(
        NotificationRow.recipient == "dev-exceptions", NotificationRow.subject == "SLA waiting for file level 2: syn_sla_team_sends"))
    assert told == 1  # in two teams of the level: told once
    # phase 7.39, T6: the notice names the level's impact and each team's on-call number (assumption 13)
    (level2,) = db_session.scalars(select(NotificationRow.body).where(
        NotificationRow.recipient == "dev-operator", NotificationRow.subject == "SLA waiting for file level 2: syn_sla_team_sends"))
    assert (f"Waiting for file, level 2. Impact: {IMPACT} Team: IT Operations L1, on call: +44 7700 900101; "
            "Operations Head, on call: not set. 30 minutes after the breach (") in level2


def test_a_team_that_lost_its_on_call_number_is_recorded_not_sent_with_no_address(db_session):
    desk = team(db_session, "Night desk", on_call="+44 7700 900103")
    feed, _ = live_feed(db_session, "syn_sla_lost_number")
    save(db_session, feed, body(("exceptions_over_tolerance", None, [row(1, 0, desk.team_id, channels=["sms"])])))
    TeamRepository(db_session).add_version(team=TeamInput(name="Night desk", side="receiver", users=["dev-exceptions"]),
                                           decided_by="dev-backend-team", team_id=desk.team_id)
    load = certified_load(db_session, feed, "held")
    assert check(db_session, feed, datetime.now(UTC) + timedelta(minutes=1)).sent == 1
    (got,) = db_session.execute(select(EscalationTeamSendRow.channel, EscalationTeamSendRow.status, EscalationTeamSendRow.address,
                                       EscalationTeamSendRow.team_version).where(EscalationTeamSendRow.feed_id == feed)).all()
    assert tuple(got) == ("sms", "not_sent", None, 2) and load.status == "held"


# ---------------------------------------------------------------- old breaches


def test_an_old_late_breach_escalates_on_its_converted_ladder_and_is_never_doubled(db_session):
    feed, _ = live_feed(db_session, "syn_sla_old_late", live_at=NOW)
    config = save(db_session, feed, LEGACY).sla
    due = next_due()
    db_session.execute(text(
        "INSERT INTO sla_breaches (feed_id, event, due_at, sla_config_id, breached_at, opened_at, detail) "
        "VALUES (:f, 'late', :d, :c, :b, :b, 'Opened before 0059.')"), {"f": feed, "d": due, "c": config.id, "b": due + GRACE})
    done = check(db_session, feed, due + GRACE + timedelta(minutes=30))
    assert (done.opened, done.sent) == (0, 2)  # no waiting_for_file breach for the same due; levels 1 and 2 of late
    assert list(db_session.scalars(select(SlaBreachRow.event).where(SlaBreachRow.feed_id == feed))) == ["late"]
    assert db_session.scalar(select(func.count()).select_from(NotificationRow).where(
        NotificationRow.subject == "SLA late level 2: syn_sla_old_late")) == 1
    with pytest.raises(DBAPIError, match="uq_sla_breaches_one_per_due"):
        with db_session.begin_nested():
            db_session.execute(text(
                "INSERT INTO sla_breaches (feed_id, event, due_at, sla_config_id, breached_at, opened_at, detail) "
                "VALUES (:f, 'waiting_for_file', :d, :c, :b, :b, 'Again.')"),
                {"f": feed, "d": due, "c": config.id, "b": due + GRACE})


# ---------------------------------------------------------------- what else reads the SLA


def test_the_missing_alert_stays_quiet_when_waiting_for_file_or_upstream_delayed_is_configured(db_session):
    t = team(db_session, "Alert desk")
    after = next_due() + GRACE + timedelta(minutes=1)
    notifier = InAppNotifier(db_session)
    for event, quiet in (("waiting_for_file", True), ("upstream_delayed", True), ("load_failed", False)):
        feed, _ = live_feed(db_session, f"syn_sla_alert_{event[:8]}", live_at=NOW)
        save(db_session, feed, body((event, None, [row(1, 0, t.team_id)])))
        alerts = record_missing_alerts(db_session, feed_id=feed, notifier=notifier, now=after)
        assert (alerts == []) is quiet, event


def test_the_job_definition_holds_the_events_with_ids_only(db_session, feed):
    t = team(db_session, "Job desk", email="job@amaze.example")
    config = save(db_session, feed, body(("running_long", 40, [row(1, 0, t.team_id, channels=["in_app", "email"])]),
                                         ("load_failed", None, [row(1, 0, t.team_id), row(2, 15, t.team_id, impact=IMPACT)]))).sla
    assert job_definition("syn_x", "X", JobSettings(sla=config))["sla"] == {"events": [
        {"event": "running_long", "sla_minutes": 40, "ladder": [
            {"level": 1, "after": 0, "side": "receiver", "team_id": str(t.team_id), "channels": ["in_app", "email"],
             "impact": None}]},
        {"event": "load_failed", "sla_minutes": None, "ladder": [
            {"level": 1, "after": 0, "side": "receiver", "team_id": str(t.team_id), "channels": ["in_app"], "impact": None},
            {"level": 2, "after": 15, "side": "receiver", "team_id": str(t.team_id), "channels": ["in_app"], "impact": IMPACT}]}]}


# ---------------------------------------------------------------- the API: both bodies; the read names teams and the catalogue

@pytest.fixture
async def client(db_session, migrated_engine):
    async with running_app(engine=migrated_engine, settings=Settings(_env_file=None), session=db_session) as c:
        yield c


@pytest.mark.anyio
async def test_the_api_takes_the_table_and_the_7_31_body_and_shows_teams_and_the_catalogue(client, db_session, feed):
    t = team(db_session, "API desk", users=("dev-operator",), on_call="+44 7700 900104")
    headers = {"X-Dev-User": "dev-backend-team"}
    new = await client.post(f"/api/amaze/feeds/{feed}/sla", headers=headers,
                            json=body(("load_failed", None, [row(1, 0, t.team_id, channels=["in_app", "sms"])])))
    assert new.status_code == 200, new.text
    assert new.json()["sla"]["events"][0]["ladder"][0]["channels"] == ["in_app", "sms"]
    old = await client.post(f"/api/amaze/feeds/{feed}/sla", headers=headers,
                            json={"failed": [{"level": 1, "minutes": 0, "recipients": ["dev-exceptions"]}]})
    assert old.status_code == 200, old.text
    assert [e["event"] for e in old.json()["sla"]["events"]] == ["wrong_format", "empty_file", "exceptions_over_tolerance",
                                                                 "load_failed"]
    bad = await client.post(f"/api/amaze/feeds/{feed}/sla", headers=headers,
                            json=body(("load_failed", None, [row(1, 0, t.team_id, channels=["email"])])))
    assert bad.status_code == 422 and "API desk has no group email" in bad.text
    shown = (await client.get(f"/api/amaze/feeds/{feed}/sla", headers={"X-Dev-User": "dev-data-steward"})).json()
    assert [c["code"] for c in shown["catalogue"]][:2] == ["waiting_for_file", "upstream_delayed"]
    assert "API desk" in [x["name"] for x in shown["teams"]] and "Eden Exceptions" in [x["name"] for x in shown["teams"]]
    assert shown["wait_minutes"] is None  # no schedule: the wait period is not set
