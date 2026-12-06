"""Phase 7.32c (plan docs/plans/phase-7.32c.md): the cross-reference rule can be shown live. The first 80 of the 120 demo prices
carry the ISIN of a bond in SYN_Bond_Reference_v1; the other 40 have an ISIN no bond has (scripts/make_demo_data.py; every ISIN
stays unique). With the bonds released and set as a load dependency of the prices, the template "isin exists in
syn_bond_reference" is back-tested (40 of 120 rows, under the "more than half" limit), added, approved, and a prices load is
scored with it: held, because 40 prices name no known instrument. tests/test_demo_data_scores.py is unchanged.
(Phase 7.32b's version showed the rule refused with 100% of the rows flagged: the demo feeds shared no value.)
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
RULE = "isin_exists_in_syn_bond_reference"
UNMATCHED = 40  # the prices rows whose ISIN no bond has (the plan's T1)


async def start(r, folder, feed):
    code, name, schedule = feed
    stored = await r.client.post("/api/amaze/uploads", params={"filename": name}, headers={**OP, **OCTET},
                                 content=(folder / name).read_bytes())
    assert stored.status_code == 200, stored.text
    confirmed = await r.client.post(f"/api/amaze/uploads/{stored.json()['upload_id']}/confirm", headers=OP, json={
        "filename": name, "feed_code": code, "feed_name": code, "sheet": None, "header_row": None, "schedule": schedule})
    assert confirmed.status_code == 200, confirmed.text
    return confirmed.json()["onboarding_id"], confirmed.json()["feed_id"]


async def test_the_isin_rule_between_the_demo_feeds_flags_the_unmatched_rows_and_scores_the_load(own_schema, tmp_path):  # noqa: F811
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
        assert RULE in offered
        added = await r.call("POST", f"/{oid}/items", json={"kind": "rule", "template": RULE})
        payload = added["proposal"]["payload"]  # the answer is {proposal, workspace}
        assert payload["references"] == [{"feed_code": "syn_bond_reference", "element_key": "isin"}]
        back = payload["backtest"]
        assert (back["status"], back["flagged_rows"], back["total_rows"]) == ("ran", UNMATCHED, 120)

        await advance_to(r, oid, "go_live")
        await run_the_pipeline(r.client, prices)
        await r.call("POST", f"/{oid}/approve", json={"visibility": "open"})
        r.worker.drain()  # the prices' first load, scored with the rule
        assert committed(r.engine, "SELECT x.rule_key, p.status FROM rules x JOIN proposals p ON p.id = x.proposal_id "
                                   "WHERE x.rule_key = 'isin_exists_in_syn_bond_reference'") == [(RULE, "approved")]
        from apps.api.deps import get_daily_fetch
        from apps.api.main import app

        app.dependency_overrides[get_daily_fetch] = lambda: r.ctx.load_now.__self__  # as test_demo_data_scores does
        second = "SYN_EOD_Prices_v2_2026-12-01.xlsx"
        base = f"/api/amaze/feeds/{prices}"
        put = await r.client.post(f"{base}/files", params={"filename": second}, headers={**OP, **OCTET},
                                  content=(folder / second).read_bytes())
        assert put.status_code == 200, put.text
        loaded = await r.client.post(f"{base}/loads", json={}, headers={"X-Dev-User": "dev-exceptions"})
        assert loaded.status_code == 200, loaded.text
        scored = committed(r.engine, "SELECT l.status, c.outcome, c.rows, c.flagged_rows, c.trust_score::text "
                                     "FROM load_certifications c JOIN loads l ON l.id = c.load_id "
                                     "JOIN feeds f ON f.id = l.feed_id WHERE f.code = 'syn_eod_prices' "
                                     "ORDER BY l.received_at")
        # The prices' first load: 1 row without a price source + the 40 rows no bond has = 41 of 120, 65.8: held (below 90).
        # The second file: 53 of 123 flagged, 56.9: held. Each load's rule flags are counted from its own records.
        assert scored == [("held", "held_consumers_warned", 120, 1 + UNMATCHED, "65.8"),
                          ("held", "held_consumers_warned", 123, 53, "56.9")]
        by_rule = committed(r.engine, "SELECT count(*) FROM standard_records s JOIN loads l ON l.id = s.load_id "
                                      "JOIN feeds f ON f.id = l.feed_id WHERE f.code = 'syn_eod_prices' "
                                      f"AND l.purpose = 'scheduled' AND '{RULE}' = ANY(s.flags) "
                                      "GROUP BY l.received_at ORDER BY l.received_at")
        assert by_rule == [(UNMATCHED,), (UNMATCHED + 1,)]  # the second file repeats rows 31, 61, 91: only row 91 is of the 40
