"""Phase 7.38, T3: Add rule -> Describe it, through the API (plan docs/plans/phase-7.38.md, sections 3 and 6).

Words -> the RuleBuilderAgent's spec -> code's SQL -> a preview on the feed's latest file (every flagged row, paged) -> Add item,
stored as today's manual rules: back-tested first, then the steward's and the checker's decisions. Add is refused
(preview_required) unless the latest preview of the spec is by the same person, has exactly the SQL being added and ran on the
feed's current latest file. The bond demo file (scripts/make_demo_data.py) is onboarded on the mock up to the Rules step; its
ROUND_LOT is 100, 1000 or 5000 (20, 37 and 23 of 80 rows).
"""

from __future__ import annotations

import hashlib
from uuid import UUID

import openpyxl
import pytest
from sqlalchemy import text

from core.repositories.source_fetches import SourceFetchRepository
from tests.schedules import ONE_TIME
from tests.test_api_onboarding import OCTET, OP, STEWARD, Real, advance_to
from tests.test_commit_visibility import committed, own_schema  # noqa: F401 (own_schema is a fixture)
from tests.test_demo_data_scores import generate

pytestmark = pytest.mark.anyio

BOND = "SYN_Bond_Reference_v1.xlsx"
LOT_100 = ('SELECT _row FROM curated WHERE ("lot_size" IS NOT NULL AND "lot_size" % 100 <> 0)')
LOT_1000 = LOT_100.replace("100 <>", "1000 <>")


def lots(folder) -> list[int]:
    rows = list(openpyxl.load_workbook(folder / BOND)["SYN_Bond_Reference"].values)
    i = rows[0].index("ROUND_LOT")
    return [r[i] for r in rows[1:]]


def with_value(spec: dict, value: str) -> dict:
    [condition] = spec["conditions"]
    return {**spec, "conditions": [{**condition, "value": value}]}


async def onboarded_to_rules(r, folder):
    stored = await r.client.post("/api/amaze/uploads", params={"filename": BOND}, headers={**OP, **OCTET},
                                 content=(folder / BOND).read_bytes())
    assert stored.status_code == 200, stored.text
    confirmed = await r.client.post(f"/api/amaze/uploads/{stored.json()['upload_id']}/confirm", headers=OP, json={
        "filename": BOND, "feed_code": "syn_bond_reference", "feed_name": "Bonds", "sheet": None, "header_row": None,
        "schedule": ONE_TIME})
    assert confirmed.status_code == 200, confirmed.text
    oid, feed = confirmed.json()["onboarding_id"], confirmed.json()["feed_id"]
    await advance_to(r, oid, "rules")
    return oid, feed


def rule_proposals(engine, feed) -> list[tuple]:
    return committed(engine, "SELECT payload->>'rule_key', status, origin FROM proposals WHERE kind = 'rule' "
                             f"AND feed_id = '{feed}' AND origin = 'manual' ORDER BY created_at")


async def test_words_to_spec_to_sql_to_every_flagged_row_to_the_stored_rule(own_schema, tmp_path):  # noqa: F811
    folder = generate(tmp_path / "demo")
    expected = [n for n, lot in enumerate(lots(folder), start=1) if lot == 100]
    assert len(expected) == 20
    async with Real(own_schema, tmp_path).app() as r:
        oid, feed = await onboarded_to_rules(r, folder)

        # words -> the agent's spec and code's SQL (the Query panel)
        built = await r.call("POST", f"/{oid}/rule-specs", json={"request": "lot size is a multiple of 100"})
        assert built["outcome"] == "rule_spec_built" and built["rule_key"] == "lot_size_in_whole_lots"
        assert built["description"] == "Lot size is a multiple of 100." and built["notes"] == []
        assert built["query"] == {"outcome": "rule_compiled", "sql": LOT_100, "element_keys": ["lot_size"],
                                  "references": []}
        assert {"key": "lot_size", "data_type": "integer"} in built["columns"] and built["references"] == []
        assert "multiple_of" in built["operators"]["integer"] and built["comparisons"]["string"] == ["=", "!="]
        spec, sid = built["spec"], built["proposal_id"]
        item = {"kind": "rule", "spec": spec, "built_from": sid, "rule_key": "lot_size_in_whole_lots",
                "description": "Lot size is a multiple of 100."}

        # adding before any preview is refused
        refused = await r.call("POST", f"/{oid}/items", json=item, expect=409)
        assert refused["detail"].startswith("preview_required")

        # a chip edit is compiled by code, with no model call
        calls = committed(r.engine, "SELECT count(*) FROM proposal_log")
        edited = with_value(spec, "1000")
        assert (await r.call("POST", f"/{oid}/rule-specs/compile", json={"spec": edited}))["sql"] == LOT_1000
        bad = await r.call("POST", f"/{oid}/rule-specs/compile", json={"spec": with_value(spec, "lots")})
        assert bad["outcome"] == "bad_value" and bad["column"] == "lot_size"
        assert committed(r.engine, "SELECT count(*) FROM proposal_log") == calls

        # the preview: every flagged row, paged, with its row number and the rule's columns
        shown = await r.call("POST", f"/{oid}/rule-specs/{sid}/preview", json={"spec": edited, "size": 8})
        assert shown["outcome"] == "rule_previewed" and shown["sql"] == LOT_1000
        rows = shown["rows"]
        assert rows["outcome"] == "rows_shown" and rows["counts"]["rows"] == 80 and rows["counts"]["failing"] == 20
        assert rows["columns"][0] == {"key": "lot_size", "affected": True}
        assert rows["distribution"]["values"] == [{"value": "100", "rows": 20}]
        seen = [row["row"] for row in rows["rows"]]
        for page in (2, 3):
            more = await r.call("GET", f"/{oid}/rule-previews/{shown['preview_id']}/rows",
                                params={"page": page, "size": 8})
            assert more["page"] == page
            seen += [row["row"] for row in more["rows"]]
            assert all(row["values"]["lot_size"] == 100 and not row["passes"] for row in more["rows"])
        assert seen == expected  # every flagged row, in file order, numbered as in the file
        [preview] = committed(r.engine, "SELECT user_id, sql, sql_sha256, file_sha256, rows, flagged, fetch_id::text "
                                        "FROM rule_previews")
        fetch = committed(r.engine, f"SELECT id::text, blob_ref FROM source_fetches WHERE feed_id = '{feed}' "
                                    "AND outcome = 'fetched' ORDER BY created_at DESC LIMIT 1")[0]
        assert preview[:2] == ("dev-operator", LOT_1000) and preview[2] == hashlib.sha256(LOT_1000.encode()).hexdigest()
        assert preview[3] == hashlib.sha256(r.blobs.get(fetch[1])).hexdigest()
        assert preview[4:] == (80, 20, fetch[0])

        # the chips changed back after the preview: refused; then the previewed spec is added
        refused = await r.call("POST", f"/{oid}/items", json=item, expect=409)
        assert refused["detail"].startswith("preview_required")
        added = await r.call("POST", f"/{oid}/items", json={**item, "spec": edited,
                                                            "description": "Lot size is a multiple of 1000."})
        payload = added["proposal"]["payload"]
        assert payload["sql"] == LOT_1000 and payload["element_keys"] == ["lot_size"] and payload["built_from"] == sid
        assert payload["spec"] == edited and payload["spec_edited"] is True and payload["backtest"]["status"] == "ran"
        assert added["proposal"]["origin"] == "manual" and added["proposal"]["author"] == "dev-operator"
        assert committed(r.engine, f"SELECT p.status, a.decided_by, a.note FROM proposals p JOIN approvals a "
                                   f"ON a.proposal_id = p.id WHERE p.id = '{sid}'") == [("approved", "dev-operator", "edited")]

        # Approve & next: the steward's and the checker's decisions store it; its SQL is the previewed SQL
        await r.call("POST", f"/{oid}/approve", json={})
        assert committed(r.engine, f"SELECT sql FROM rules WHERE feed_id = '{feed}' "
                                   "AND rule_key = 'lot_size_in_whole_lots'") == [(LOT_1000,)]


async def test_a_refused_back_test_stores_nothing_and_only_the_asker_decides_the_spec(own_schema, tmp_path):  # noqa: F811
    folder = generate(tmp_path / "demo")
    async with Real(own_schema, tmp_path).app() as r:
        oid, feed = await onboarded_to_rules(r, folder)
        before = rule_proposals(r.engine, feed)

        built = await r.call("POST", f"/{oid}/rule-specs", json={"request": "lot size is a multiple of 5000"})
        sid = built["proposal_id"]
        shown = await r.call("POST", f"/{oid}/rule-specs/{sid}/preview", json={"spec": built["spec"], "size": 50})
        assert shown["rows"]["counts"]["failing"] == 57
        item = {"kind": "rule", "spec": built["spec"], "built_from": sid, "rule_key": built["rule_key"],
                "description": built["description"]}
        refused = await r.call("POST", f"/{oid}/items", json=item, expect=422)
        assert "more than half" in refused["detail"]
        assert rule_proposals(r.engine, feed) == before  # nothing stored
        assert committed(r.engine, f"SELECT status FROM proposals WHERE id = '{sid}'") == [("pending",)]

        # another steward neither previews, adds nor abandons it
        for method, path, body in (("POST", f"/{oid}/rule-specs/{sid}/preview", {"spec": built["spec"], "size": 5}),
                                   ("POST", f"/{oid}/rule-specs/{sid}/abandon", None),
                                   ("POST", f"/{oid}/items", item)):
            other = await r.call(method, path, json=body, user=STEWARD, expect=403)
            assert other["detail"].startswith("not_your_rule_spec"), other
        abandoned = await r.call("POST", f"/{oid}/rule-specs/{sid}/abandon")
        assert abandoned == {"outcome": "rule_spec_abandoned", "proposal_id": sid}
        assert committed(r.engine, f"SELECT p.status, a.note FROM proposals p JOIN approvals a ON a.proposal_id = p.id "
                                   f"WHERE p.id = '{sid}'") == [("rejected", "abandoned")]
        assert (await r.call("POST", f"/{oid}/rule-specs/{sid}/abandon", expect=409))["detail"]

        # a newer file since the preview needs a new preview
        built = await r.call("POST", f"/{oid}/rule-specs", json={"request": "lot size is a multiple of 100"})
        sid = built["proposal_id"]
        await r.call("POST", f"/{oid}/rule-specs/{sid}/preview", json={"spec": built["spec"], "size": 5})
        with r.sf() as session:
            latest = SourceFetchRepository(session).latest_fetched(UUID(feed))
            SourceFetchRepository(session).record(feed_id=UUID(feed), outcome="fetched", blob_ref=latest.blob_ref,
                                                  size_bytes=latest.size_bytes)
            session.commit()
        item = {"kind": "rule", "spec": built["spec"], "built_from": sid, "rule_key": built["rule_key"],
                "description": built["description"]}
        refused = await r.call("POST", f"/{oid}/items", json=item, expect=409)
        assert refused["detail"].startswith("preview_required") and "newer file" in refused["detail"]
        await r.call("POST", f"/{oid}/rule-specs/{sid}/preview", json={"spec": built["spec"], "size": 5})
        added = await r.call("POST", f"/{oid}/items", json=item)
        assert added["proposal"]["payload"]["sql"] == LOT_100 and added["proposal"]["payload"]["spec_edited"] is False
        assert committed(r.engine, f"SELECT p.status, a.note FROM proposals p JOIN approvals a ON a.proposal_id = p.id "
                                   f"WHERE p.id = '{sid}'") == [("approved", None)]


async def test_the_preview_is_checked_again_under_the_lock_and_a_rejected_onboarding_takes_no_action(own_schema, tmp_path):  # noqa: F811
    """Owner's condition 2 holds between the back-test and the write: add_item() checks the preview again under the lock (the
    step functions are driven one by one, as the router calls them, with a new preview in between). Then 7.36d: a rejected
    onboarding refuses the build, a preview and abandon."""
    from core.domain.manual import ManualRule
    from core.repositories.errors import PreviewRequired
    from core.steps.onboarding import add_item, checked_rule_payload, manual_rule_input
    from ports.identity.dev import DevIdentity

    folder = generate(tmp_path / "demo")
    olive = DevIdentity().get_user("dev-operator")
    async with Real(own_schema, tmp_path).app() as r:
        oid, feed = await onboarded_to_rules(r, folder)
        built = await r.call("POST", f"/{oid}/rule-specs", json={"request": "lot size is a multiple of 100"})
        sid, spec = built["proposal_id"], built["spec"]
        await r.call("POST", f"/{oid}/rule-specs/{sid}/preview", json={"spec": spec, "size": 5})
        item = ManualRule.model_validate({"kind": "rule", "spec": spec, "built_from": sid, "rule_key": built["rule_key"],
                                          "description": built["description"]})
        with r.sf() as session:  # read, then the transaction ends, then the back-test with no session (as the router)
            agent_input, rule, own = manual_rule_input(session, session_id=UUID(oid), item=item, ctx=r.ctx, user=olive)
            session.rollback()
        payload = checked_rule_payload(agent_input, rule, own, ctx=r.ctx)
        assert payload["sql"] == LOT_100

        # a preview of other chips lands after the back-test: the write refuses
        await r.call("POST", f"/{oid}/rule-specs/{sid}/preview", json={"spec": with_value(spec, "1000"), "size": 5})
        with r.sf() as session, pytest.raises(PreviewRequired, match="changed since its last preview"):
            add_item(session, session_id=UUID(oid), item=item, user=olive, rule_payload=payload)
        # the preview is right again, but the back-tested SQL is not the previewed SQL: refused
        await r.call("POST", f"/{oid}/rule-specs/{sid}/preview", json={"spec": spec, "size": 5})
        with r.sf() as session, pytest.raises(PreviewRequired, match="while it was back-tested"):
            add_item(session, session_id=UUID(oid), item=item, user=olive,
                     rule_payload={**payload, "sql": LOT_100.replace("100", "10")})
        assert rule_proposals(r.engine, feed) == []
        assert committed(r.engine, f"SELECT status FROM proposals WHERE id = '{sid}'") == [("pending",)]

        # 7.36d: the onboarding is rejected (only sign_off() sets this; set here directly to reach the state at Rules)
        with r.sf() as session:
            session.execute(text("UPDATE onboarding_sessions SET status = 'rejected' WHERE id = :o"), {"o": oid})
            session.commit()
        for method, path, body in (("POST", f"/{oid}/rule-specs", {"request": "lot size is a multiple of 100"}),
                                   ("POST", f"/{oid}/rule-specs/{sid}/preview", {"spec": spec, "size": 5}),
                                   ("POST", f"/{oid}/rule-specs/{sid}/abandon", None)):
            refused = await r.call(method, path, json=body, expect=409)
            assert refused["detail"].startswith("onboarding_rejected"), refused
        assert committed(r.engine, f"SELECT status FROM proposals WHERE id = '{sid}'") == [("pending",)]


async def test_a_spec_cannot_be_built_from_words_by_someone_who_is_not_a_steward_or_on_another_step(own_schema, tmp_path):  # noqa: F811
    folder = generate(tmp_path / "demo")
    async with Real(own_schema, tmp_path).app() as r:
        stored = await r.client.post("/api/amaze/uploads", params={"filename": BOND}, headers={**OP, **OCTET},
                                     content=(folder / BOND).read_bytes())
        confirmed = await r.client.post(f"/api/amaze/uploads/{stored.json()['upload_id']}/confirm", headers=OP, json={
            "filename": BOND, "feed_code": "syn_bond_reference", "feed_name": "Bonds", "sheet": None,
            "header_row": None, "schedule": ONE_TIME})
        oid = confirmed.json()["onboarding_id"]
        early = await r.call("POST", f"/{oid}/rule-specs", json={"request": "lot size is a multiple of 100"}, expect=409)
        assert "rules" in early["detail"]
        await advance_to(r, oid, "rules")
        checker = {"X-Dev-User": "dev-checker"}
        await r.call("POST", f"/{oid}/rule-specs", json={"request": "lot size is a multiple of 100"}, user=checker,
                     expect=403)
        await r.call("POST", f"/{oid}/rule-specs", json={"request": "  "}, expect=422)
