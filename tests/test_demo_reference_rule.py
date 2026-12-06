"""Phase 7.32b, demo (plan docs/plans/phase-7.32b.md, "Demo"): the two demo feeds share identifier elements (isin and
instrument_id), so with the bonds as a load dependency of the prices, the Rules step offers the prices an exists_in_feed
template for each. Their values never meet (equities SYN-EQ-... and ISIN bodies from 100000; bonds SYN-BD-... and from 500000),
so each rule flags every row of the prices file, and the back-test returns it: more than half the history is flagged, the rule is
not added (422), and no load is scored with it. This file records that; tests/test_demo_data_scores.py is unchanged.
"""

from __future__ import annotations

import pytest

from tests.schedules import ONE_TIME, SCHEDULE
from tests.test_api_onboarding import OCTET, OP, Real, advance_to, run_the_pipeline
from tests.test_commit_visibility import committed, own_schema  # noqa: F401 (own_schema is a fixture)
from tests.test_demo_data_scores import generate

pytestmark = pytest.mark.anyio

BONDS = ("syn_bond_reference", "SYN_Bond_Reference_v1.xlsx", ONE_TIME)
PRICES = ("syn_eod_prices", "SYN_EOD_Prices_v1_2026-11-30.xlsx", SCHEDULE)
TEAM = {"X-Dev-User": "dev-backend-team"}


async def start(r, folder, feed):
    code, name, schedule = feed
    stored = await r.client.post("/api/amaze/uploads", params={"filename": name}, headers={**OP, **OCTET},
                                 content=(folder / name).read_bytes())
    assert stored.status_code == 200, stored.text
    confirmed = await r.client.post(f"/api/amaze/uploads/{stored.json()['upload_id']}/confirm", headers=OP, json={
        "filename": name, "feed_code": code, "feed_name": code, "sheet": None, "header_row": None, "schedule": schedule})
    assert confirmed.status_code == 200, confirmed.text
    return confirmed.json()["onboarding_id"], confirmed.json()["feed_id"]


async def test_an_exists_in_feed_rule_between_the_demo_feeds_flags_every_row_and_is_returned(own_schema, tmp_path):  # noqa: F811
    folder = generate(tmp_path / "demo")
    async with Real(own_schema, tmp_path).app() as r:
        bonds_oid, bonds = await start(r, folder, BONDS)  # the bonds first: onboarded and released
        await advance_to(r, bonds_oid, "go_live")
        await run_the_pipeline(r.client, bonds)
        await r.call("POST", f"/{bonds_oid}/approve", json={"visibility": "open"})
        r.worker.drain()
        assert committed(r.engine, "SELECT status FROM loads WHERE purpose = 'scheduled'") == [("released",)]

        oid, prices = await start(r, folder, PRICES)
        saved = await r.client.post(f"/api/amaze/feeds/{prices}/load-dependencies", headers=TEAM,
                                    json={"depends_on": [bonds]})
        assert saved.status_code == 200, saved.text
        await advance_to(r, oid, "rules")
        inputs = (await r.call("GET", f"/{oid}"))["inputs"]
        offered = sorted(t["rule_key"] for t in inputs["rule_templates"] if t["template"] == "exists_in_feed")
        assert offered == ["instrument_id_exists_in_syn_bond_reference", "isin_exists_in_syn_bond_reference"]
        assert sorted(r_["element_key"] for r_ in inputs["rule_references"]) == ["instrument_id", "isin"]
        for key in offered:
            refused = await r.call("POST", f"/{oid}/items", json={"kind": "rule", "template": key}, expect=422)
            print(key, refused)
            assert "more than half" in str(refused)
            assert "(100%)" in str(refused)  # every row: no value of the prices is a bond's
