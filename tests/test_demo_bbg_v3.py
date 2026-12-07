"""Phase 7.37b, T5: v3 of the Bloomberg security master file, through the real API on the mock, as Part 9 of the demo script
shows it: onboarded from v1, marked as the source at Schedule & SLA, v2 then v3 loaded with Load now. v3's trust score and
its mastering counts are measured and pinned here; the two moved FIGIs keep their IDs, the second listing gets a new one,
and the record whose identifiers disagree is held as a match conflict. Nothing generated is committed."""

from __future__ import annotations

import pytest

from tests.schedules import SCHEDULE
from tests.test_api_onboarding import OCTET, OP, Real, advance_to, run_the_pipeline
from tests.test_commit_visibility import committed, own_schema  # noqa: F401 (own_schema is a fixture)
from tests.test_demo_data_scores import generate

pytestmark = pytest.mark.anyio

CODE = "syn_bbg_security_master"
TEAM = {"X-Dev-User": "dev-backend-team"}
# Measured 2026-12-07 (phase 7.37b): v3 is 103 rows; one_row_per_isin flags the 4 rows that share an ISIN (the second
# listing and its London line, the conflict's record and the security whose ISIN it carries); 96.1, released.
V3_SCORE = [("96.1", 103, 4, "released")]
V3_RUN = [(102, 1, 3, 0)]  # mastered, new IDs, versions (the new listing's three tables), gone


async def test_v3_keeps_moved_figis_lists_a_new_listing_and_holds_one_conflict(own_schema, tmp_path):  # noqa: F811
    folder = generate(tmp_path / "demo")
    async with Real(own_schema, tmp_path).app() as r:
        from apps.api.deps import get_daily_fetch
        from apps.api.main import app

        app.dependency_overrides[get_daily_fetch] = lambda: r.ctx.load_now.__self__
        first = "SYN_BBG_Security_Master_v1.csv"
        stored = await r.client.post("/api/amaze/uploads", params={"filename": first}, headers={**OP, **OCTET},
                                     content=(folder / first).read_bytes())
        confirmed = await r.client.post(f"/api/amaze/uploads/{stored.json()['upload_id']}/confirm", headers=OP, json={
            "filename": first, "feed_code": CODE, "feed_name": "Synthetic Bloomberg security master", "sheet": None,
            "header_row": None, "schedule": SCHEDULE})
        assert confirmed.status_code == 200, confirmed.text
        oid, feed = confirmed.json()["onboarding_id"], confirmed.json()["feed_id"]
        await advance_to(r, oid, "schedule")
        marked = await r.client.post(f"/api/amaze/feeds/{feed}/master-source",
                                     json={"kind": "security_master", "provider": "bloomberg"}, headers=TEAM)
        assert marked.status_code == 200, marked.text
        await advance_to(r, oid, "go_live")
        await run_the_pipeline(r.client, feed)
        await r.call("POST", f"/{oid}/approve", json={"visibility": "open"})
        r.worker.drain()  # the first load (v1)
        ids_v2 = None
        for name in ("SYN_BBG_Security_Master_v2.csv", "SYN_BBG_Security_Master_v3.csv"):
            put = await r.client.post(f"/api/amaze/feeds/{feed}/files", params={"filename": name}, headers={**OP, **OCTET},
                                      content=(folder / name).read_bytes())
            assert put.status_code == 200, put.text
            loaded = await r.client.post(f"/api/amaze/feeds/{feed}/loads", json={}, headers={"X-Dev-User": "dev-exceptions"})
            assert loaded.status_code == 200, loaded.text
            if ids_v2 is None:
                ids_v2 = set(committed(r.engine, "SELECT internal_id FROM securities"))
        scores = committed(r.engine, "SELECT c.trust_score::text, c.rows, c.flagged_rows, l.status FROM load_certifications c "
                                     "JOIN loads l ON l.id = c.load_id ORDER BY l.received_at")
        runs = committed(r.engine, "SELECT m.securities, m.new_securities, m.versions, m.gone FROM mastering_runs m "
                                   "JOIN loads l ON l.id = m.load_id ORDER BY l.received_at")
        conflicts = committed(r.engine, "SELECT row_number, array_length(options, 1), new_allowed FROM match_conflicts")
        ids_v3 = set(committed(r.engine, "SELECT internal_id FROM securities"))
        print(CODE, scores, runs, conflicts, len(ids_v3 - ids_v2))
        assert [s[0] for s in scores[:2]] == ["100.0", "100.0"]
        flagged_by = committed(r.engine, "SELECT f, count(*) FROM standard_records s, unnest(s.flags) f WHERE s.load_id = "
                                         "(SELECT id FROM loads ORDER BY received_at DESC LIMIT 1) GROUP BY f")
        assert flagged_by == [("one_row_per_isin", 4)]
        assert [tuple(s) for s in scores[2:]] == V3_SCORE
        assert runs[:2] == [(100, 100, 300, 0), (101, 3, 15, 2)]
        assert runs[2:] == V3_RUN
        assert conflicts == [(103, 2, True)] and len(ids_v3 - ids_v2) == 1
