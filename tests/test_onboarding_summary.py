"""Phase 7.31b, T4 (plan docs/plans/phase-7.31b.md, assumption 16): on go-live each stakeholder gets the completion summary
with a link to the feed: in-app for users and for contacts with a user id, recorded `external_pending` (its email, never
delivered) for other contacts. One send per stakeholder per go-live; a rejected go-live sends nothing. No model call."""

from __future__ import annotations

from sqlalchemy import func, select

from core.domain.contacts import ContactInput
from core.repositories.contacts import ContactRepository
from core.repositories.tables import MessageSendRow
from core.steps.stakeholders import set_stakeholders
from ports.identity.dev import DevIdentity
from ports.notify.inapp import NotificationRow
from tests.test_s11_go_live import decide, prepare, world  # noqa: F401 (world is a fixture)

IDENTITY = DevIdentity()
OPERATOR = IDENTITY.get_user("dev-operator")


def stakeholders(w, *, users=(), contacts=()):
    set_stakeholders(w.session, feed_id=w.feed, users=list(users), contacts=list(contacts), user=OPERATOR, identity=IDENTITY)


def summaries(w, recipient):
    return list(w.session.scalars(select(NotificationRow).where(NotificationRow.recipient == recipient,
                                                                NotificationRow.subject == "Onboarded: syn_go_live")))


def sent(w):
    return sorted(((m.channel, m.user_id, m.email) for m in w.session.scalars(
        select(MessageSendRow).where(MessageSendRow.feed_id == w.feed, MessageSendRow.reason == "onboarding_summary"))),
        key=str)


def contact(w, name, email, user_id=None):
    return ContactRepository(w.session).add_version(contact=ContactInput(name=name, email=email, organisation="Vendor",
                                                                         side="sender", user_id=user_id),
                                                    decided_by="dev-backend-team").contact_id


def test_users_are_told_in_app_with_the_summary_and_a_link(world):  # noqa: F811
    stakeholders(world, users=["dev-requester", "dev-data-steward"])
    result = decide(world, prepare(world))
    for person in ("dev-requester", "dev-data-steward"):
        (note,) = summaries(world, person)
        assert note.link == f"#/feed/{world.feed}" and "mapped" in note.body and f"#/feed/{world.feed}" in note.body
    assert sent(world) == [("inapp", "dev-data-steward", None), ("inapp", "dev-requester", None)]
    assert result.stakeholders_told == 2


def test_an_external_contact_is_recorded_not_delivered_and_a_contact_with_a_user_is_told_in_app(world):  # noqa: F811
    pat = contact(world, "Pat Provider", "pat@vendor.example")
    desk = contact(world, "Vendor desk", "desk@vendor.example", user_id="dev-requester")
    stakeholders(world, contacts=[pat, desk])
    before = world.session.scalar(select(func.count()).select_from(NotificationRow))
    decide(world, prepare(world))
    assert sent(world) == [("external_pending", None, "pat@vendor.example"), ("inapp", "dev-requester", None)]
    assert len(summaries(world, "dev-requester")) == 1
    # the only notices are the 7.x go-live notices and the desk's summary: nothing went to Pat
    new = world.session.scalars(select(NotificationRow).offset(before)).all()
    assert [n.subject for n in new if n.subject.startswith("Onboarded")] == ["Onboarded: syn_go_live"]


def test_a_second_go_live_sends_again(world):  # noqa: F811
    stakeholders(world, users=["dev-requester"])
    decide(world, prepare(world))
    decide(world, prepare(world))
    assert len(summaries(world, "dev-requester")) == 2 and len(sent(world)) == 2


def test_a_rejected_go_live_sends_nothing(world):  # noqa: F811
    stakeholders(world, users=["dev-requester"], contacts=[contact(world, "Pat", "pat@vendor.example")])
    decide(world, prepare(world), decision="rejected", note="Map the note column first.", back_to_step="06")
    assert summaries(world, "dev-requester") == [] and sent(world) == []


def test_no_stakeholders_sends_no_summary(world):  # noqa: F811
    assert decide(world, prepare(world)).stakeholders_told == 0 and sent(world) == []
