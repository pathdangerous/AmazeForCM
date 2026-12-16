"""Phase 7.30, T5: the trust scores the demo script states, measured on the workbooks scripts/make_demo_data.py writes.

Each feed is onboarded from its v1 through the real API on the mock (a rule that needs a decision is rejected, every other
proposed rule is approved, every cannot-map column is ignored), then its v2 is stored and loaded. The bond feed also gets
the lot-size rule the demo script adds by hand (LOT_RULE; no template offers it for lot_size), through the same route as
the screen's "Write the SQL myself": back-tested by check_manual_rule(), written by add_item(), approved with the step.
Nothing generated is
committed: the workbooks are built in tmp_path.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import openpyxl
import pytest

from tests.schedules import ONE_TIME, SCHEDULE
from tests.test_api_onboarding import OCTET, OP, Real, advance_to, run_the_pipeline
from tests.test_commit_visibility import committed, own_schema  # noqa: F401 (own_schema is a fixture)

pytestmark = pytest.mark.anyio

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "make_demo_data.py"
FEEDS = {
    "syn_eod_prices": ("SYN_EOD_Prices_v1_2026-11-30.xlsx", "SYN_EOD_Prices_v2_2026-12-01.xlsx", SCHEDULE),
    "syn_bond_reference": ("SYN_Bond_Reference_v1.xlsx", "SYN_Bond_Reference_v2.xlsx", ONE_TIME),
}
# The SQL has the shape of the in_whole_lots template (core/steps/rule_candidates.py), with lot_size for volume.
LOT_RULE = {"kind": "rule", "rule_key": "lot_size_in_whole_lots", "description": "Lot size is a multiple of 100",
            "sql": 'SELECT _row FROM curated WHERE "lot_size" % 100 <> 0', "element_keys": ["lot_size"]}


def generate(folder: Path) -> Path:
    subprocess.run([sys.executable, str(SCRIPT), str(folder)], check=True, capture_output=True)
    return folder


@pytest.mark.parametrize("code, expected", [("syn_eod_prices", ["100.0", "88.6"]),
                                            ("syn_bond_reference", ["98.8", "86.6"])])
async def test_the_demo_files_score_what_the_script_says(own_schema, tmp_path, code, expected):  # noqa: F811
    first, second, schedule = FEEDS[code]
    folder = generate(tmp_path / "demo")
    async with Real(own_schema, tmp_path).app() as r:
        from apps.api.deps import get_daily_fetch
        from apps.api.main import app

        app.dependency_overrides[get_daily_fetch] = lambda: r.ctx.load_now.__self__
        stored = await r.client.post("/api/amaze/uploads", params={"filename": first}, headers={**OP, **OCTET},
                                     content=(folder / first).read_bytes())
        assert stored.status_code == 200, stored.text
        confirmed = await r.client.post(f"/api/amaze/uploads/{stored.json()['upload_id']}/confirm", headers=OP, json={
            "filename": first, "feed_code": code, "feed_name": code, "sheet": None, "header_row": None,
            "schedule": schedule})
        assert confirmed.status_code == 200, confirmed.text
        oid, feed = confirmed.json()["onboarding_id"], confirmed.json()["feed_id"]
        if code == "syn_bond_reference":
            await advance_to(r, oid, "rules")
            await r.call("POST", f"/{oid}/items", json=LOT_RULE)
        await advance_to(r, oid, "go_live")
        await run_the_pipeline(r.client, feed)
        await r.call("POST", f"/{oid}/approve", json={"visibility": "open"})
        r.worker.drain()  # the first load
        base = f"/api/amaze/feeds/{feed}"
        put = await r.client.post(f"{base}/files", params={"filename": second}, headers={**OP, **OCTET},
                                  content=(folder / second).read_bytes())
        assert put.status_code == 200, put.text
        loaded = await r.client.post(f"{base}/loads", json={}, headers={"X-Dev-User": "dev-exceptions"})
        assert loaded.status_code == 200, loaded.text
        scores = committed(r.engine, "SELECT c.trust_score::text FROM load_certifications c JOIN loads l "
                                     "ON l.id = c.load_id ORDER BY l.received_at")
        print(code, [s[0] for s in scores], committed(r.engine, "SELECT c.rows, c.flagged_rows FROM load_certifications c "
                                                             "JOIN loads l ON l.id = c.load_id ORDER BY l.received_at"))
        assert [s[0] for s in scores] == expected
        if code == "syn_bond_reference":
            assert committed(r.engine, "SELECT p.status, p.origin FROM rules x JOIN proposals p ON p.id = x.proposal_id "
                                       "WHERE x.rule_key = 'lot_size_in_whole_lots'") == [("approved", "manual")]


@pytest.mark.parametrize("name", ["SYN_Bond_Reference_v1.xlsx", "SYN_Bond_Reference_v2.xlsx",
                                  "SYN_Bond_Reference_v2_breaking.xlsx"])
def test_every_bond_workbook_ends_with_the_abc_column(tmp_path, name):
    sheet = openpyxl.load_workbook(generate(tmp_path) / name)["SYN_Bond_Reference"]  # not read_only: that leaves the file open
    rows = list(sheet.values)
    assert rows[0][-1] == "ABC"
    assert all(re.fullmatch(r"[A-Z]\d", row[-1]) for row in rows[1:])


async def test_abc_is_a_cannot_map_column_at_the_mapping_step(own_schema, tmp_path):  # noqa: F811
    first = FEEDS["syn_bond_reference"][0]
    folder = generate(tmp_path / "demo")
    async with Real(own_schema, tmp_path).app() as r:
        stored = await r.client.post("/api/amaze/uploads", params={"filename": first}, headers={**OP, **OCTET},
                                     content=(folder / first).read_bytes())
        confirmed = await r.client.post(f"/api/amaze/uploads/{stored.json()['upload_id']}/confirm", headers=OP, json={
            "filename": first, "feed_code": "syn_bond_reference", "feed_name": "Bonds", "sheet": None,
            "header_row": None, "schedule": ONE_TIME})
        assert confirmed.status_code == 200, confirmed.text
        oid = confirmed.json()["onboarding_id"]
        await advance_to(r, oid, "mapping")
        shown = await r.call("GET", f"/{oid}")
        assert "ABC" in [c["column"] for c in shown["cannot_map"]]
