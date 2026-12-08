"""Phase 7.31, T5 (plan docs/plans/phase-7.31.md, assumption 23): the demo script's SLA path, on the workbooks
scripts/make_demo_data.py writes and through the real API on the mock. SYN_Bond_Reference is onboarded from v1 (as
tests/test_demo_data_scores.py does, with the hand-written lot-size rule). Phase 7.31b: Olive adds the provider's contact and
sets the SLA in the onboarding's Schedule & SLA step (failed: level 1 Eden at 0 minutes, level 2 Olive at 1 minute; the
provider's side level 1 the contact); v2 is stored and loaded and is held at 86.6; the check, with `now` injected, tells Eden
at once, records the provider's message (external_pending, not delivered) and tells Olive a minute later, each once."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy.orm import Session

from core.steps.sla_check import check_slas
from ports.notify.inapp import InAppNotifier
from tests.test_api_onboarding import OCTET, OP, Real, advance_to, run_the_pipeline
from tests.test_commit_visibility import committed, own_schema  # noqa: F401 (own_schema is a fixture)
from tests.test_demo_data_scores import FEEDS, LOT_RULE, generate

pytestmark = pytest.mark.anyio

EDEN = {"X-Dev-User": "dev-exceptions"}
PROVIDER = {"name": "Pat Provider", "email": "pat@vendor.example", "organisation": "Synthetic Vendor", "side": "sender"}
LADDER = {"failed": [{"level": 1, "minutes": 0, "recipients": ["dev-exceptions"]},
                     {"level": 2, "minutes": 1, "recipients": ["dev-operator"]}]}


async def test_bond_v2_held_at_86_6_pages_eden_then_olive_a_minute_later(own_schema, tmp_path):  # noqa: F811
    code = "syn_bond_reference"
    first, second, schedule = FEEDS[code]
    folder = generate(tmp_path / "demo")
    async with Real(own_schema, tmp_path).app() as r:
        from apps.api.deps import get_daily_fetch
        from apps.api.main import app

        app.dependency_overrides[get_daily_fetch] = lambda: r.ctx.load_now.__self__
        stored = await r.client.post("/api/amaze/uploads", params={"filename": first}, headers={**OP, **OCTET},
                                     content=(folder / first).read_bytes())
        confirmed = await r.client.post(f"/api/amaze/uploads/{stored.json()['upload_id']}/confirm", headers=OP, json={
            "filename": first, "feed_code": code, "feed_name": code, "sheet": None, "header_row": None, "schedule": schedule})
        assert confirmed.status_code == 200, confirmed.text
        oid, feed = confirmed.json()["onboarding_id"], confirmed.json()["feed_id"]
        base = f"/api/amaze/feeds/{feed}"
        await advance_to(r, oid, "rules")
        await r.call("POST", f"/{oid}/items", json=LOT_RULE)
        # 7.31b: Olive adds the provider's contact on Contacts, then sets the SLA in the onboarding's Schedule & SLA step
        await advance_to(r, oid, "schedule")
        pat = await r.client.post("/api/amaze/contacts", headers=OP, json=PROVIDER)
        assert pat.status_code == 200, pat.text
        sla = await r.client.post(f"{base}/sla", headers=OP, json={
            **LADDER, "sender": {"failed": [{"level": 1, "minutes": 0, "contacts": [pat.json()["contact"]["contact_id"]]}]}})
        assert sla.status_code == 200 and sla.json()["sla"]["version"] == 1, sla.text
        await advance_to(r, oid, "go_live")
        await run_the_pipeline(r.client, feed)
        await r.call("POST", f"/{oid}/approve", json={"visibility": "open"})
        r.worker.drain()  # the first load: released at 98.8
        put = await r.client.post(f"{base}/files", params={"filename": second}, headers={**OP, **OCTET},
                                  content=(folder / second).read_bytes())
        assert put.status_code == 200, put.text
        loaded = await r.client.post(f"{base}/loads", json={}, headers=EDEN)
        assert loaded.status_code == 200 and loaded.json()["result"]["load"] == "held", loaded.text
        (held_at,) = committed(r.engine, "SELECT l.finished_at FROM loads l JOIN load_certifications c ON c.load_id = l.id "
                                         "WHERE c.trust_score = 86.6 AND l.status = 'held'")[0]

        def check(now):
            return check_slas(lambda: Session(r.engine), now=now, notifier_for=InAppNotifier, dropzone_root=None)

        def told(person):
            return committed(r.engine, "SELECT subject FROM notifications WHERE recipient = :p AND subject LIKE 'SLA %'",
                             p=person)

        first_check = check(held_at + timedelta(seconds=5))
        assert (first_check.opened, first_check.sent) == (1, 2)  # our level 1 and the provider's level 1
        assert told("dev-exceptions") == [("SLA exceptions over tolerance level 1: syn_bond_reference",)] and told("dev-operator") == []
        assert committed(r.engine, "SELECT channel, email FROM message_sends WHERE reason = 'sla_escalation'") == [
            ("external_pending", "pat@vendor.example")]  # recorded, never delivered
        assert check(held_at + timedelta(seconds=30)).sent == 0  # not a minute yet
        a_minute_on = check(held_at + timedelta(minutes=1, seconds=5))
        assert a_minute_on.sent == 1
        assert told("dev-operator") == [("SLA exceptions over tolerance level 2: syn_bond_reference",)]
        assert check(held_at + timedelta(minutes=2)).sent == 0
        assert len(told("dev-exceptions")) == 1
        shown = (await r.client.get(f"{base}/sla", headers=EDEN)).json()
        assert shown["counts"]["exceptions_over_tolerance"] == 1  # 7.39: held below the threshold
        assert sorted((s["side"], s["level"]) for s in shown["breaches"][0]["sends"]) == [
            ("receiver", 1), ("receiver", 2), ("sender", 1)]
