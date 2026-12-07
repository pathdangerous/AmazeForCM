"""Phase 7.36c: deciding an item through the onboarding's item route.

A real model can score a profile summary below AUTO_ACCEPT_CONFIDENCE; the mock never does on the demo file, so these
tests lower it. Accept records the person's acceptance; the sign-off stays Approve & next's. Every kind an onboarding
lists has a decision path."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from apps.api.deps import get_llm_provider_port
from core.steps.onboarding import STEP_KINDS
from ports.llm.mock import MockProvider
from tests.test_api_onboarding import (  # noqa: F401 (world is a fixture)
    BASE,
    OP,
    REQUESTER,
    STEWARD,
    advance_to,
    call,
    run_the_pipeline,
    upload_and_confirm,
    workspace_of,
    world,
)

pytestmark = pytest.mark.anyio


class Unsure:
    """The mock, with the profile summary's confidence below the line and, when given, another recommendation."""

    name = "unsure"

    def __init__(self, **over) -> None:
        self.inner, self.over = MockProvider(), {"confidence": 0.5, **over}

    def complete(self, **kw):
        result = self.inner.complete(**kw)
        if kw["prompt_id"] != "profiler":
            return result
        data = {**result.output.model_dump(), **self.over}
        return result.model_copy(update={"output": kw["response_schema"].model_validate(data)})


async def started(w, provider=None) -> tuple[str, str]:
    if provider is not None:
        w.app.dependency_overrides[get_llm_provider_port]().inner = provider
    confirmed = await upload_and_confirm(w.client)
    w.worker.drain()
    return confirmed["onboarding_id"], confirmed["feed_id"]


async def summary_item(w, oid) -> dict:
    [item] = [i for i in (await workspace_of(w, oid))["items"] if i["kind"] == "profile_summary"]
    return item


def rows(w, sql, **params) -> list[tuple]:
    w.session.rollback()
    found = [tuple(r) for r in w.session.execute(text(sql), params)]
    w.session.rollback()
    return found


EVENTS = "SELECT event, actor FROM onboarding_events WHERE proposal_id = :p ORDER BY at"


async def decide(w, oid, item, body, *, user=OP, expect=200) -> dict:
    out = await call(w, "POST", f"/{oid}/items/{item['proposal_id']}/decision", json=body, user=user, expect=expect)
    w.session.rollback()
    return out


async def test_accepting_an_unsure_summary_lets_approve_and_next_sign_off(world):  # noqa: F811
    w = world
    oid, feed_id = await started(w, Unsure())
    item = await summary_item(w, oid)
    recommended = item["payload"]["recommended_outcome"]
    assert recommended != "rejected"
    assert item["needs_decision"] and not item["pre_accepted"]
    refused = await w.client.post(f"{BASE}/{oid}/approve", headers=OP, json={})
    assert refused.status_code == 409 and refused.json()["detail"]["outcome"] == "decision_needed"
    w.session.rollback()

    done = await decide(w, oid, item, {"decision": "approved"})
    assert done["result"] == {"outcome": "summary_accepted", "proposal_id": item["proposal_id"],
                              "recommended_outcome": recommended}
    now = await summary_item(w, oid)
    assert (now["status"], now["pre_accepted"], now["needs_decision"]) == ("pending", True, False)
    assert done["workspace"]["can_approve"]
    assert rows(w, EVENTS, p=item["proposal_id"]) == [("pre_accepted", "dev-operator")]
    assert rows(w, "SELECT count(*) FROM approvals WHERE proposal_id = :p", p=item["proposal_id"]) == [(0,)]

    advanced = await call(w, "POST", f"/{oid}/approve", json={})
    assert advanced["advance"]["current_step"] == "mapping"
    assert rows(w, "SELECT outcome, gaps, signed_off_by FROM feed_signoffs WHERE feed_id = :f", f=feed_id) == [
        (recommended, item["payload"]["gaps"], "dev-operator")]
    assert rows(w, "SELECT status FROM proposals WHERE id = :p", p=item["proposal_id"]) == [("approved",)]


async def test_a_pre_accepted_summary_is_as_before(world):  # noqa: F811
    w = world
    oid, _ = await started(w)
    item = await summary_item(w, oid)
    assert item["pre_accepted"] and not item["needs_decision"]
    assert rows(w, EVENTS, p=item["proposal_id"]) == [("pre_accepted", "system")]
    assert (await call(w, "POST", f"/{oid}/approve", json={}))["advance"]["current_step"] == "mapping"


async def test_only_a_person_with_the_summarys_role_accepts_it(world):  # noqa: F811
    w = world
    oid, _ = await started(w, Unsure())
    item = await summary_item(w, oid)
    for user in (STEWARD, REQUESTER):
        await decide(w, oid, item, {"decision": "approved"}, user=user, expect=403)
    assert rows(w, EVENTS, p=item["proposal_id"]) == []


@pytest.mark.parametrize("over,body", [
    ({}, {"decision": "rejected", "note": "Wrong file."}),
    ({"recommended_outcome": "rejected", "gaps": [], "reasons": ["No key."]}, {"decision": "approved"}),
])
async def test_ending_on_a_rejected_profile_is_refused_by_name_and_writes_nothing(world, over, body):  # noqa: F811
    """T2 is not built (docs/plans/phase-7.36c.md): both ways to it answer 409, never 404."""
    w = world
    oid, feed_id = await started(w, Unsure(**over))
    item = await summary_item(w, oid)
    refused = await decide(w, oid, item, body, expect=409)
    assert "rejected" in refused["detail"]
    assert rows(w, EVENTS, p=item["proposal_id"]) == []
    assert rows(w, "SELECT status FROM proposals WHERE id = :p", p=item["proposal_id"]) == [("pending",)]
    assert rows(w, "SELECT stage FROM feeds WHERE id = :f", f=feed_id) == [("candidate",)]


async def test_every_kind_an_onboarding_lists_has_a_decision_path(world):  # noqa: F811
    w = world
    oid, feed_id = await started(w, Unsure())
    decided: set[str] = set()

    async def approve_one(kind: str, **body) -> None:
        item = next(i for i in (await workspace_of(w, oid))["items"] if i["kind"] == kind and i["status"] == "pending")
        if kind == "mapping":
            body.setdefault("choice", item["payload"]["candidates"][0])
        await decide(w, oid, item, {"decision": "approved", **body})
        decided.add(kind)

    await approve_one("profile_action")
    await approve_one("profile_summary")
    await call(w, "POST", f"/{oid}/approve", json={})  # not advance_to(): it would settle the cannot-map columns
    w.worker.drain()
    column = (await workspace_of(w, oid))["cannot_map"][0]["column"]
    await call(w, "POST", f"/{oid}/cannot-map", json={"action": "request", "columns": [column]})
    w.session.rollback()
    await approve_one("mapping")
    await advance_to(w, oid, "glossary")
    await approve_one("glossary_element", choice=0)
    await advance_to(w, oid, "transformations")
    await approve_one("transformation")
    await advance_to(w, oid, "rules")
    await approve_one("rule")
    await advance_to(w, oid, "go_live")
    await run_the_pipeline(w.client, feed_id)
    await approve_one("review_summary")

    assert decided == {kind for kinds in STEP_KINDS.values() for kind in kinds}
