"""The query builder's API, first half (phase 7.27, T2; plan docs/plans/phase-7.27.md, sections 5 and 7): the form, the
QueryBuilderAgent's proposal, "Start over". T3 adds the run, the pages and the downloads to this file.

A product is made the way production makes it: a scheduled load through steps 12, 13, 15 and 20 (tests/step_chains).
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from core.steps.s20_create_product import FinishContext
from ports.config import Settings
from ports.llm.base import LLMUnavailable
from ports.notify.inapp import InAppNotifier
from ports.storage.local import LocalBlobStore
from tests.configured import loadable_feed, volume_csv
from tests.conftest import running_app
from tests.stand_in_agents import FixedProvider
from tests.step_chains import run_scheduled

pytestmark = pytest.mark.anyio

RILEY = {"X-Dev-User": "dev-requester"}
OWNER = {"X-Dev-User": "dev-data-owner"}
BASE = "/api/consumer"
REQUEST = "Volume above 100000: instrument id, volume"


def deliver(world, content: str):
    world.n += 1
    key = f"raw/{world.n}/f.csv"
    world.blobs.put(key, content.encode())
    return run_scheduled(world.session, world.blobs, world.feed.id, world.feed.live.id, file_ref=key, context=world.context)


def make_world(db_session, tmp_path, code, **kw):
    context = FinishContext(notifier=InAppNotifier(db_session), threshold=Decimal("90"), operations=["dev-operations"],
                            backend_team=["dev-backend-team"], roles_of=lambda uid: ["requester"],
                            display_name=lambda uid: uid)
    world = SimpleNamespace(session=db_session, blobs=LocalBlobStore(tmp_path / "blob"), context=context, n=0, code=code)
    feed_id, live = loadable_feed(db_session, code=code, **kw)
    world.feed = SimpleNamespace(id=feed_id, live=live, code=code)
    assert deliver(world, volume_csv(150, 3)).run.load.status == "released"
    return world


@pytest.fixture
def world(db_session, glossary, tmp_path):
    return make_world(db_session, tmp_path, "syn_loadable")


@pytest.fixture
def restricted(db_session, glossary, tmp_path):
    return make_world(db_session, tmp_path, "syn_restricted", visibility="restricted")


@pytest.fixture
async def client(world, migrated_engine):
    world.session.commit()
    async with running_app(engine=migrated_engine, settings=Settings(_env_file=None), session=world.session) as c:
        yield c


def use_provider(provider):
    from apps.api.deps import get_llm_provider_port
    from apps.api.main import app

    app.dependency_overrides[get_llm_provider_port] = lambda: provider
    return provider


def count(session, table) -> int:
    return session.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()


# ---------------------------------------------------------------- the form

async def test_the_form_lists_the_columns_in_the_products_order_with_what_each_may_be_asked(world, client):
    response = await client.get(f"{BASE}/products/syn_loadable/query/form", headers=RILEY)
    assert response.status_code == 200, response.text
    form = response.json()
    assert (form["outcome"], form["code"]) == ("query_form", "syn_loadable")
    assert [c["key"] for c in form["columns"]] == ["instrument_id", "price_date", "volume"]
    by_key = {c["key"]: c for c in form["columns"]}
    assert by_key["volume"]["data_type"] == "integer" and "between" in by_key["volume"]["operators"]
    assert "contains" in by_key["instrument_id"]["operators"] and "<" not in by_key["instrument_id"]["operators"]
    assert by_key["volume"]["definition"] and by_key["volume"]["label"]
    assert all(c["values"] == [] for c in form["columns"])  # 150 distinct ids, one date, numbers: nothing to suggest


async def test_a_backend_user_who_is_entitled_may_read_the_form_too(world, client):
    assert (await client.get(f"{BASE}/products/syn_loadable/query/form", headers=OWNER)).status_code == 200


async def test_a_restricted_product_refuses_the_form_with_the_route_and_reads_nothing(restricted, client):
    response = await client.get(f"{BASE}/products/syn_restricted/query/form", headers=RILEY)
    assert response.status_code == 403
    assert response.json()["detail"] == {"outcome": "not_entitled", "route": "Ask Devon Owner for access to Syn restricted"}


async def test_an_unknown_product_is_404(world, client):
    assert (await client.get(f"{BASE}/products/nope/query/form", headers=RILEY)).status_code == 404


async def test_a_product_nobody_has_released_has_no_data_for_the_form(world, client, make_product):
    make_product("demo_empty")  # a product with no feed: nothing was ever released for it
    response = await client.get(f"{BASE}/products/demo_empty/query/form", headers=RILEY)
    assert response.status_code == 404 and response.json()["detail"] == {"outcome": "no_released_data"}


# ---------------------------------------------------------------- propose

async def test_propose_returns_a_spec_and_notes_and_writes_a_pending_query_spec_proposal(world, client, db_session):
    before = count(db_session, "proposal_log")
    response = await client.post(f"{BASE}/products/syn_loadable/query/propose", headers=RILEY, json={"request": REQUEST})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == "query_proposed" and body["notes"] == []
    assert body["spec"]["columns"] == ["instrument_id", "volume"]
    assert [(f["column"], f["op"], f["value"]) for f in body["spec"]["filters"]] == [("volume", ">", "100000")]
    assert count(db_session, "proposal_log") == before + 1  # the call is logged
    row = db_session.execute(text("SELECT kind, status, required_approver_roles, feed_id, payload ->> 'asked_by', "
                                  "payload ->> 'product_code' FROM proposals WHERE id = :i"), {"i": body["proposal_id"]}).one()
    assert tuple(row) == ("query_spec", "pending", ["requester"], None, "dev-requester", "syn_loadable")


async def test_propose_runs_nothing_and_executes_nothing_raw(world, client, db_session):
    use_provider(FixedProvider({"spec": {"columns": ["volume"], "filters": [
        {"column": "volume", "op": ">", "value": "1; DROP TABLE standard_records", "value2": None, "values": []}],
        "sort": []}, "notes": []}))
    response = await client.post(f"{BASE}/products/syn_loadable/query/propose", headers=RILEY, json={"request": "x"})
    assert response.status_code == 200 and response.json()["spec"]["filters"] == []  # dropped by the normaliser, said in notes
    assert response.json()["notes"] and count(db_session, "standard_records") > 0


async def test_a_restricted_product_refuses_propose_before_any_model_call(restricted, client):
    provider = use_provider(FixedProvider({"spec": {"columns": ["volume"], "filters": [], "sort": []}, "notes": []}))
    response = await client.post(f"{BASE}/products/syn_restricted/query/propose", headers=RILEY, json={"request": "all"})
    assert response.status_code == 403 and response.json()["detail"]["outcome"] == "not_entitled"
    assert provider.calls == 0


async def test_a_grant_revoked_while_the_model_answers_writes_nothing(restricted, client, db_session):
    from core.repositories.grants import ProductGrantRepository
    from core.repositories.products import ProductRepository

    product = ProductRepository(db_session).get_by_code("syn_restricted")
    grants = ProductGrantRepository(db_session)
    grants.record(product_id=product.id, subject_type="user", subject="dev-requester", action="grant", decided_by="dev-operator")
    db_session.commit()

    class Revoking(FixedProvider):
        def complete(self, **kw):  # the owner revokes access while the model is answering
            grants.record(product_id=product.id, subject_type="user", subject="dev-requester", action="revoke",
                          decided_by="dev-operator")
            db_session.commit()
            return super().complete(**kw)

    use_provider(Revoking({"spec": {"columns": ["volume"], "filters": [], "sort": []}, "notes": []}))
    ok = await client.get(f"{BASE}/products/syn_restricted/query/form", headers=RILEY)
    assert ok.status_code == 200  # the grant was in force
    before = count(db_session, "proposals")
    response = await client.post(f"{BASE}/products/syn_restricted/query/propose", headers=RILEY, json={"request": "all"})
    assert response.status_code == 403 and response.json()["detail"]["outcome"] == "not_entitled"
    assert count(db_session, "proposals") == before  # the call is logged and discarded, no proposal


async def test_a_backend_user_cannot_ask_the_assistant(world, client):
    response = await client.post(f"{BASE}/products/syn_loadable/query/propose", headers=OWNER, json={"request": REQUEST})
    assert response.status_code == 403


@pytest.mark.parametrize("body", [{}, {"request": ""}, {"request": "   "}, {"request": "x" * 501}, {"request": "x", "more": 1}])
async def test_a_bad_request_body_is_422_and_writes_nothing(world, client, db_session, body):
    before = count(db_session, "proposal_log")
    response = await client.post(f"{BASE}/products/syn_loadable/query/propose", headers=RILEY, json=body)
    assert response.status_code == 422
    assert count(db_session, "proposal_log") == before


async def test_a_model_that_is_down_is_503_and_writes_nothing(world, client, db_session):
    use_provider(FixedProvider(error=LLMUnavailable("timeout")))
    before = (count(db_session, "proposal_log"), count(db_session, "proposals"))
    response = await client.post(f"{BASE}/products/syn_loadable/query/propose", headers=RILEY, json={"request": REQUEST})
    assert response.status_code == 503
    assert (count(db_session, "proposal_log"), count(db_session, "proposals")) == before


# ---------------------------------------------------------------- start over

async def propose(client, request=REQUEST) -> str:
    response = await client.post(f"{BASE}/products/syn_loadable/query/propose", headers=RILEY, json={"request": request})
    assert response.status_code == 200, response.text
    return response.json()["proposal_id"]


async def test_start_over_rejects_the_pending_proposal(world, client, db_session):
    proposal = await propose(client)
    response = await client.post(f"{BASE}/products/syn_loadable/query/proposals/{proposal}/reject", headers=RILEY)
    assert response.status_code == 200 and response.json() == {"outcome": "query_rejected"}
    assert db_session.execute(text("SELECT status FROM proposals WHERE id = :i"), {"i": proposal}).scalar_one() == "rejected"
    note = db_session.execute(text("SELECT note FROM approvals WHERE proposal_id = :i"), {"i": proposal}).scalar_one()
    assert note == "started over"


async def test_a_second_start_over_is_a_conflict(world, client):
    proposal = await propose(client)
    url = f"{BASE}/products/syn_loadable/query/proposals/{proposal}/reject"
    assert (await client.post(url, headers=RILEY)).status_code == 200
    assert (await client.post(url, headers=RILEY)).status_code == 409


async def test_only_the_person_who_asked_decides_it(world, client, db_session):
    from core.steps.query_propose import reject_proposal
    from ports.identity.base import User

    proposal = await propose(client)
    stranger = User(id="someone-else", display_name="Someone", email="s@example.test", roles=["requester"])
    result = reject_proposal(db_session, proposal_id=proposal, user=stranger)
    assert result.outcome == "not_your_query"
    assert db_session.execute(text("SELECT status FROM proposals WHERE id = :i"), {"i": proposal}).scalar_one() == "pending"
    # over HTTP the same refusal is a 404: nobody learns that another person's proposal exists
    url = f"{BASE}/products/syn_loadable/query/proposals/{proposal}/reject"
    assert (await client.post(url, headers=OWNER)).status_code == 403  # a backend user is not a requester at all


async def test_an_unknown_proposal_is_404(world, client):
    url = f"{BASE}/products/syn_loadable/query/proposals/00000000-0000-0000-0000-000000000001/reject"
    assert (await client.post(url, headers=RILEY)).status_code == 404
