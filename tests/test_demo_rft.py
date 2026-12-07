"""Phase 7.37c, T6: Part 10 of the demo script through the real API on the mock. Bloomberg v1 is onboarded, marked as the
Bloomberg source and loaded (Part 9); then SYN_RFT_Security_Master_v1 is onboarded, marked as the Refinitiv source at Schedule
& SLA, goes live and loads. Its conflict is decided in Match conflicts; the gold copy shows Refinitiv's shares and Bloomberg's
GICS sector; Bloomberg first for shares outstanding changes only the 30 that differ. The Refinitiv load's trust score and the
mastering and gold counts are measured and pinned here. Nothing generated is committed: the files are built in tmp_path."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.schedules import SCHEDULE
from tests.test_api_onboarding import OCTET, OP, Real, advance_to, run_the_pipeline
from tests.test_commit_visibility import committed, own_schema  # noqa: F401 (own_schema is a fixture)
from tests.test_demo_data_scores import generate

pytestmark = pytest.mark.anyio

TEAM = {"X-Dev-User": "dev-backend-team"}
MANIFEST = json.loads((Path(__file__).resolve().parent.parent / "fixtures" / "masters"
                       / "SYN_RFT_Security_Master_v1_manifest.json").read_text(encoding="utf-8"))
# Measured 2026-12-08 (phase 7.37c), pinned, in the demo's order (all of Part 9 first: Bloomberg v1, v2, v3 and its conflict
# decided Same as the ISIN-and-MIC security). The Refinitiv load: 100 rows, none flagged (the blank yields and betas pass
# "is not negative"), released. Two conflicts: the planted one (ISIN and MIC of Bloomberg row 65, SEDOL1 of row 16) and the
# record of Bloomberg row 22, whose SEDOL1 Part 9's decision gave to AMZ000021 as well. Mastering: 98 securities, 10 new IDs,
# 2436 values (98 x 25 cells less 14 blanks), none gone (Refinitiv writes no events), none skipped. Refinitiv's gold rows:
# 827 = 10 Refinitiv-only x 25 + 30 shares + 19 free floats (its overrides, where the values differ; the 20th is row 22's,
# held as a conflict) + 88 x 6 Refinitiv-only fields (ric, perm_id, issuer_perm_id, trbc_economic_sector, trbc_industry,
# price_date).
RFT_SCORE = [("100.0", 100, 0, "released")]
RFT_RUN = [(98, 10, 2436, 0, 0)]
GOLD = [("refinitiv", 827)]


async def onboard(r, folder: Path, name: str, code: str, label: str, provider: str) -> str:
    stored = await r.client.post("/api/amaze/uploads", params={"filename": name}, headers={**OP, **OCTET},
                                 content=(folder / name).read_bytes())
    assert stored.status_code == 200, stored.text
    confirmed = await r.client.post(f"/api/amaze/uploads/{stored.json()['upload_id']}/confirm", headers=OP, json={
        "filename": name, "feed_code": code, "feed_name": label, "sheet": None, "header_row": None, "schedule": SCHEDULE})
    assert confirmed.status_code == 200, confirmed.text
    oid, feed = confirmed.json()["onboarding_id"], confirmed.json()["feed_id"]
    await advance_to(r, oid, "schedule")
    marked = await r.client.post(f"/api/amaze/feeds/{feed}/master-source",
                                 json={"kind": "security_master", "provider": provider}, headers=TEAM)
    assert marked.status_code == 200, marked.text
    await advance_to(r, oid, "go_live")
    await run_the_pipeline(r.client, feed)
    await r.call("POST", f"/{oid}/approve", json={"visibility": "open"})
    r.worker.drain()  # the first load
    return feed


async def test_part_10_masters_refinitiv_beside_bloomberg_and_builds_the_gold_copy(own_schema, tmp_path):  # noqa: F811
    folder = generate(tmp_path / "demo")
    async with Real(own_schema, tmp_path).app() as r:
        from apps.api.deps import get_daily_fetch
        from apps.api.main import app

        app.dependency_overrides[get_daily_fetch] = lambda: r.ctx.load_now.__self__
        bbg = await onboard(r, folder, "SYN_BBG_Security_Master_v1.csv", "syn_bbg_security_master",
                            "Synthetic Bloomberg security master", "bloomberg")
        for name in ("SYN_BBG_Security_Master_v2.csv", "SYN_BBG_Security_Master_v3.csv"):  # the rest of Part 9
            put = await r.client.post(f"/api/amaze/feeds/{bbg}/files", params={"filename": name}, headers={**OP, **OCTET},
                                      content=(folder / name).read_bytes())
            assert put.status_code == 200, put.text
            loaded = await r.client.post(f"/api/amaze/feeds/{bbg}/loads", json={}, headers={"X-Dev-User": "dev-exceptions"})
            assert loaded.status_code == 200, loaded.text
        [v3] = (await r.client.get("/api/amaze/masters/conflicts", params={"status": "open"}, headers=TEAM)).json()["conflicts"]
        isin_mic = next(p["internal_ids"][0] for p in v3["pointed"] if p["step"] == "isin_mic")  # Part 9: Same as AMZ000021
        decided = await r.client.post(f"/api/amaze/masters/conflicts/{v3['id']}/decision",
                                      json={"decision": "same_as", "internal_id": isin_mic}, headers=TEAM)
        assert decided.status_code == 200, decided.text
        rft = await onboard(r, folder, "SYN_RFT_Security_Master_v1.csv", "syn_rft_security_master",
                            "Synthetic Refinitiv security master", "refinitiv")
        mapped = committed(r.engine, "SELECT count(*) FROM mappings WHERE feed_id = :f", f=rft)
        score = committed(r.engine, "SELECT c.trust_score::text, c.rows, c.flagged_rows, l.status FROM load_certifications c "
                                    "JOIN loads l ON l.id = c.load_id WHERE l.feed_id = :f", f=rft)
        run = committed(r.engine, "SELECT securities, new_securities, versions, gone, skipped_rows FROM mastering_runs "
                                  "WHERE feed_id = :f", f=rft)
        gold = committed(r.engine, "SELECT provider, count(*) FROM security_gold WHERE feed_id = :f GROUP BY provider", f=rft)
        open_ = committed(r.engine, "SELECT c.row_number, c.options FROM match_conflicts c LEFT JOIN match_conflict_decisions d "
                                    "ON d.conflict_id = c.id WHERE d.id IS NULL ORDER BY c.row_number")
        print("rft", mapped, score, run, gold, open_)
        assert mapped == [(25,)]  # every Refinitiv column maps
        assert score == RFT_SCORE and run == RFT_RUN and gold == GOLD

        # 2. the conflicts, for a person: each record is Same as the security its ISIN and MIC name
        def internal(figi: str) -> str:
            return committed(r.engine, "SELECT internal_id FROM securities WHERE provider_id = :f", f=figi)[0][0]

        torn = next(c for c in MANIFEST["rows"] if c["kind"] == "conflict_isin_vs_sedol")
        row22 = next(c for c in MANIFEST["rows"] if c.get("bbg_row") == 22)
        listed = (await r.client.get("/api/amaze/masters/conflicts", params={"status": "open"}, headers=TEAM)).json()
        assert sorted(tuple(sorted(o["internal_id"] for o in c["options"])) for c in listed["conflicts"]) == sorted(
            [tuple(sorted([internal(torn["bbg_figi"]), internal(torn["sedol_points_to_figi"])])),
             tuple(sorted([internal(row22["bbg_figi"]), "AMZ000021"]))])
        shares_ids = [internal(m["bbg_figi"]) for m in MANIFEST["rows"] if "shares_outstanding_differs" in m["notes"]]
        assert [i for i in shares_ids if committed(  # all 30 from Refinitiv (its override)
            r.engine, "SELECT provider FROM security_gold WHERE internal_id = :i AND element_key = 'eqy_sh_out' "
                      "ORDER BY created_at DESC LIMIT 1", i=i) != [("refinitiv",)]] == []
        for conflict in listed["conflicts"]:
            assert conflict["provider"] == "refinitiv"
            assert conflict["pointed"][0]["identifiers"] == {"PERM_ID": conflict["provider_id"]}
            same = next(p["internal_ids"][0] for p in conflict["pointed"] if p["step"] == "isin_mic")
            decided = await r.client.post(f"/api/amaze/masters/conflicts/{conflict['id']}/decision",
                                          json={"decision": "same_as", "internal_id": same}, headers=TEAM)
            assert decided.status_code == 200, decided.text
            print("decided", conflict["row_number"], same, [o["internal_id"] for o in conflict["options"]])
        assert committed(r.engine, "SELECT count(*) FROM securities WHERE provider = 'refinitiv'") == [(10,)]

        # 3 and 4. shares from Refinitiv, GICS from Bloomberg, both providers' values shown

        def field(shown: dict, label: str) -> dict:
            return next(f for s in shown["gold"] for f in s["fields"] if f["label"] == label)

        shares_row = next(m for m in MANIFEST["rows"] if "shares_outstanding_differs" in m["notes"])
        shown = (await r.client.get(f"/api/amaze/masters/securities/{internal(shares_row['bbg_figi'])}", headers=TEAM)).json()
        shares = field(shown, "EQY_SH_OUT")
        assert (shares["provider"], shares["disagree"]) == ("refinitiv", True)
        assert set(shares["values"]) == {"bloomberg", "refinitiv"}
        gics_row = next(m for m in MANIFEST["rows"] if "gics_sector_differs" in m["notes"])
        shown = (await r.client.get(f"/api/amaze/masters/securities/{internal(gics_row['bbg_figi'])}", headers=TEAM)).json()
        gics = field(shown, "GICS_SECTOR_NAME")
        assert (gics["provider"], gics["disagree"]) == ("bloomberg", True)

        # 5. Bloomberg first for shares outstanding: only the 30 that differ change, with history
        rules = (await r.client.get("/api/amaze/masters/gold-rules", headers=TEAM)).json()["current"]
        saved = await r.client.post("/api/amaze/masters/gold-rules", headers=TEAM, json={
            "default_order": rules["default_order"],
            "overrides": {**rules["overrides"], "eqy_sh_out": ["bloomberg", "refinitiv"]}})
        assert saved.status_code == 200, saved.text
        assert (saved.json()["outcome"], saved.json()["gold"]) == ("gold_rules_saved", 30)
        shown = (await r.client.get(f"/api/amaze/masters/securities/{internal(shares_row['bbg_figi'])}", headers=TEAM)).json()
        assert [h["provider"] for h in field(shown, "EQY_SH_OUT")["history"]] == ["bloomberg", "refinitiv", "bloomberg"]
