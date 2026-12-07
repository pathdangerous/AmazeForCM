"""Phase 7.37a, T5: the trust scores of SYN_BBG_Security_Master v1 and v2, measured on the files scripts/make_demo_data.py
writes and pinned here, and what Part 9 of the demo script shows: the feed is onboarded from v1 through the real API on the
mock (as tests/test_demo_data_scores.py does: a rule that needs a decision is rejected, every other proposed rule approved),
marked as the Bloomberg security master source at Schedule & SLA, goes live and loads; v2 is stored and loaded with Load now.
Each released load is mastered by the job. Nothing generated is committed: the files are built in tmp_path."""

from __future__ import annotations

import pytest

from tests.schedules import SCHEDULE
from tests.test_api_onboarding import OCTET, OP, Real, advance_to, run_the_pipeline
from tests.test_commit_visibility import committed, own_schema  # noqa: F401 (own_schema is a fixture)
from tests.test_demo_data_scores import generate

pytestmark = pytest.mark.anyio

FIRST, SECOND = "SYN_BBG_Security_Master_v1.csv", "SYN_BBG_Security_Master_v2.csv"
CODE = "syn_bbg_security_master"
TEAM = {"X-Dev-User": "dev-backend-team"}
# Measured 2026-12-07 (phase 7.37a): v1 100 rows, 0 flagged; v2 101 rows, 0 flagged; both released.
PINNED = ["100.0", "100.0"]


async def test_the_bbg_security_master_scores_what_is_pinned_and_is_mastered(own_schema, tmp_path):  # noqa: F811
    folder = generate(tmp_path / "demo")
    async with Real(own_schema, tmp_path).app() as r:
        from apps.api.deps import get_daily_fetch
        from apps.api.main import app

        app.dependency_overrides[get_daily_fetch] = lambda: r.ctx.load_now.__self__
        stored = await r.client.post("/api/amaze/uploads", params={"filename": FIRST}, headers={**OP, **OCTET},
                                     content=(folder / FIRST).read_bytes())
        assert stored.status_code == 200, stored.text
        confirmed = await r.client.post(f"/api/amaze/uploads/{stored.json()['upload_id']}/confirm", headers=OP, json={
            "filename": FIRST, "feed_code": CODE, "feed_name": "Synthetic Bloomberg security master", "sheet": None,
            "header_row": None, "schedule": SCHEDULE})
        assert confirmed.status_code == 200, confirmed.text
        oid, feed = confirmed.json()["onboarding_id"], confirmed.json()["feed_id"]
        await advance_to(r, oid, "schedule")
        marked = await r.client.post(f"/api/amaze/feeds/{feed}/master-source",
                                     json={"kind": "security_master", "provider": "bloomberg"}, headers=TEAM)
        assert marked.status_code == 200, marked.text
        await advance_to(r, oid, "go_live")
        mapped = committed(r.engine, "SELECT count(*) FROM mappings WHERE feed_id = :f", f=feed)
        await run_the_pipeline(r.client, feed)
        await r.call("POST", f"/{oid}/approve", json={"visibility": "open"})
        r.worker.drain()  # the first load
        base = f"/api/amaze/feeds/{feed}"
        put = await r.client.post(f"{base}/files", params={"filename": SECOND}, headers={**OP, **OCTET},
                                  content=(folder / SECOND).read_bytes())
        assert put.status_code == 200, put.text
        loaded = await r.client.post(f"{base}/loads", json={}, headers={"X-Dev-User": "dev-exceptions"})
        assert loaded.status_code == 200, loaded.text
        scores = committed(r.engine, "SELECT c.trust_score::text, c.rows, c.flagged_rows, l.status FROM load_certifications c "
                                     "JOIN loads l ON l.id = c.load_id ORDER BY l.received_at")
        runs = committed(r.engine, "SELECT m.outcome, m.securities, m.new_securities, m.versions, m.gone FROM mastering_runs m "
                                   "JOIN loads l ON l.id = m.load_id ORDER BY l.received_at")
        print(CODE, mapped, scores, runs)
        assert mapped == [(69,)]  # the mock mapped every column
        assert [s[0] for s in scores] == PINNED and [s[3] for s in scores] == ["released", "released"]
        assert runs == [("mastered", 100, 100, 300, 0), ("mastered", 101, 3, 15, 2)]
        assert committed(r.engine, "SELECT count(*) FROM securities") == [(103,)]
