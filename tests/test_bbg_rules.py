"""Phase 7.42, T2: the agent's rules on Bhupen's v1 flag exactly his four real errors.

The harness of tests/test_demo_data_scores.py: the glossary owner uploads fixtures/bbg/bbg_glossary_upload.csv and approves
its proposals (the story's first step), then v1 is onboarded through the real API on the mock. Every proposed rule is
approved (none needs a decision), the feed goes live after a passed pipeline run, and the first load is certified. The rules
flag rows 32 (ISIN, 11 characters), 75 (CUSIP, 8), 122 and 156 (FIGI, 10 and 9) and no other row; none flags more than 10
rows in its back-test.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.schedules import SCHEDULE
from tests.test_api_onboarding import OCTET, OP, Real, advance_to, run_the_pipeline, workspace_of
from tests.test_commit_visibility import committed, own_schema  # noqa: F401 (own_schema is a fixture)

pytestmark = pytest.mark.anyio

BBG = Path(__file__).resolve().parent.parent / "fixtures" / "bbg"
V1 = BBG / "BBG_Security_master.xlsx"
GLOSSARY = BBG / "bbg_glossary_upload.csv"
NO_IDENTIFIER = [12, 17, 35, 38, 53, 54, 55, 57, 79, 93, 97, 103, 107, 108, 138, 141, 159, 160, 162, 174, 180, 186, 199]
OWNER = {"X-Dev-User": "dev-glossary-owner"}


async def upload_the_glossary(client) -> None:
    uploaded = await client.post("/api/amaze/glossary/uploads", params={"filename": GLOSSARY.name},
                                 headers={**OWNER, **OCTET}, content=GLOSSARY.read_bytes())
    assert uploaded.status_code == 200, uploaded.text
    ids = [r["proposal_id"] for r in uploaded.json()["rows"] if r["proposal_id"]]
    decided = await client.post("/api/amaze/glossary/imports/decision", headers=OWNER,
                                json={"proposal_ids": ids, "decision": "approved"})
    assert decided.status_code == 200, decided.text
    assert {i["outcome"] for i in decided.json()["items"]} == {"approved"}


async def test_the_agent_rules_flag_exactly_the_four_real_errors(own_schema, tmp_path):  # noqa: F811
    async with Real(own_schema, tmp_path).app() as r:
        await upload_the_glossary(r.client)
        stored = await r.client.post("/api/amaze/uploads", params={"filename": V1.name}, headers={**OP, **OCTET},
                                     content=V1.read_bytes())
        assert stored.status_code == 200, stored.text
        confirmed = await r.client.post(f"/api/amaze/uploads/{stored.json()['upload_id']}/confirm", headers=OP, json={
            "filename": V1.name, "feed_code": "bbg_security_master", "feed_name": "BBG security master", "sheet": None,
            "header_row": None, "schedule": SCHEDULE})
        assert confirmed.status_code == 200, confirmed.text
        oid, feed = confirmed.json()["onboarding_id"], confirmed.json()["feed_id"]

        await advance_to(r, oid, "mapping")
        shown = await workspace_of(r, oid)
        mapped = {i["payload"]["source_field"]: i["payload"]["recommended"] for i in shown["items"]
                  if i["kind"] == "mapping"}
        assert "ID_BB_COMPANY_2" not in mapped and "ID_MIC_PRIM_EXCH_2" not in mapped  # left out at Profile
        assert (mapped["ID_COMMON"], mapped["ID_BB_SEC_NUM_SRC"]) == ("id_common", "id_bb_sec_num_src")
        assert shown["cannot_map"] == []

        await advance_to(r, oid, "rules")
        rules = [i for i in (await workspace_of(r, oid))["items"] if i["kind"] == "rule"]
        flagged = {i["payload"]["rule_key"]: i["payload"]["backtest"]["flagged_rows"] for i in rules}
        assert not [i for i in rules if i["needs_decision"]]
        assert max(n for k, n in flagged.items() if k != "one_identifier") <= 10, flagged  # 7.42b: the one named exception
        assert {k: n for k, n in flagged.items() if n} == {"figi_fixed_length": 2, "isin_fixed_length": 1,
                                                           "cusip_fixed_length": 1, "one_identifier": 23}
        assert {"one_row_per_figi", "one_row_per_id_bb_unique", "one_row_per_isin", "one_row_per_cusip",
                "one_row_per_parsekyable_des", "sedol_fixed_length", "issuer_lei_fixed_length",
                "one_identifier"} <= set(flagged)
        assert not [k for k in flagged if k.endswith("_not_negative")]
        assert not {"isin_present", "cusip_present", "country_present", "id_cins_present"} & set(flagged)

        await advance_to(r, oid, "go_live")
        await run_the_pipeline(r.client, feed)
        await r.call("POST", f"/{oid}/approve", json={"visibility": "open"})
        r.worker.drain()  # the first load
        rows = committed(r.engine, "SELECT s.row_number FROM standard_records s JOIN load_certifications c "
                                   "ON c.load_id = s.load_id WHERE cardinality(s.flags) > 0 ORDER BY s.row_number")
        # the four real errors and the 23 rows with no ISIN, CUSIP or CINS (7.42b); none of the 23 is one of the four
        assert [n for (n,) in rows] == sorted([32, 75, 122, 156, *NO_IDENTIFIER])
        assert committed(r.engine, "SELECT trust_score::text, rows, flagged_rows FROM load_certifications") == [
            ("86.5", 200, 27)]
