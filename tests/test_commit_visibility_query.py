"""Commit visibility of the get-this-data endpoints (phase 7.27; rule of tests/test_commit_visibility.py: one test per committing
endpoint, happy path only; negative outcomes stay in tests/test_api_consumer_query.py). Each test reads what the endpoint wrote on
a separate connection, which sees only committed rows. Cost, measured at the end of the phase and stated in the report."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

from core.steps.s20_create_product import FinishContext
from ports.config import Settings
from ports.db import get_sessionmaker
from ports.notify.inapp import InAppNotifier
from ports.storage.local import LocalBlobStore
from tests.configured import loadable_feed, volume_csv
from tests.conftest import running_app
from tests.step_chains import run_scheduled
from tests.test_commit_visibility import committed, own_schema  # noqa: F401 (own_schema is a fixture)

pytestmark = pytest.mark.anyio
RILEY = {"X-Dev-User": "dev-requester"}
BASE = "/api/consumer"


@pytest.fixture
def released(own_schema, tmp_path):
    """A committed product with one released load, made the way production makes it."""
    with get_sessionmaker(own_schema)() as session:
        feed_id, live = loadable_feed(session, code="syn_loadable")
        blobs = LocalBlobStore(tmp_path / "blob")
        blobs.put("raw/1/f.csv", volume_csv(150, 3).encode())
        context = FinishContext(notifier=InAppNotifier(session), threshold=Decimal("90"), operations=["dev-operations"],
                                backend_team=["dev-backend-team"], roles_of=lambda uid: ["requester"],
                                display_name=lambda uid: uid)
        assert run_scheduled(session, blobs, feed_id, live.id, file_ref="raw/1/f.csv", context=context).run.load.status == "released"
        session.commit()
    return SimpleNamespace(engine=own_schema)


async def test_a_proposal_commits_its_call_row_and_the_pending_proposal(released):
    async with running_app(engine=released.engine, settings=Settings(_env_file=None)) as client:
        response = await client.post(f"{BASE}/products/syn_loadable/query/propose", headers=RILEY,
                                     json={"request": "Volume above 100000: instrument id, volume"})
        assert response.status_code == 200, response.text
        proposal = response.json()["proposal_id"]
    assert committed(released.engine, "SELECT kind, status, payload ->> 'asked_by' FROM proposals WHERE kind = 'query_spec'") == [
        ("query_spec", "pending", "dev-requester")]
    assert committed(released.engine, "SELECT count(*) FROM proposal_log WHERE agent_name = 'QueryBuilderAgent'") == [(1,)]
    assert committed(released.engine, f"SELECT count(*) FROM proposals WHERE id = '{proposal}'") == [(1,)]


async def test_running_the_proposal_commits_the_run_and_the_approval(released):
    async with running_app(engine=released.engine, settings=Settings(_env_file=None)) as client:
        proposed = (await client.post(f"{BASE}/products/syn_loadable/query/propose", headers=RILEY,
                                      json={"request": "Volume above 100000: instrument id, volume"})).json()
        response = await client.post(f"{BASE}/products/syn_loadable/query/runs", headers=RILEY,
                                     json={"spec": proposed["spec"], "proposal_id": proposed["proposal_id"]})
        assert response.status_code == 200, response.text
    assert committed(released.engine, "SELECT user_id, product_code, kind, rows_matched, edited FROM query_runs") == [
        ("dev-requester", "syn_loadable", "view", 3, False)]
    assert committed(released.engine, "SELECT status FROM proposals WHERE kind = 'query_spec'") == [("approved",)]


async def test_a_download_commits_its_run(released):
    async with running_app(engine=released.engine, settings=Settings(_env_file=None)) as client:
        assert (await client.get(f"{BASE}/products/syn_loadable/download.csv", headers=RILEY)).status_code == 200
    assert committed(released.engine, "SELECT kind, rows_matched, rows_returned FROM query_runs") == [("csv", 150, 150)]


SPEC = {"columns": ["instrument_id", "volume"], "sort": [],
        "filters": [{"column": "volume", "op": ">", "value": "100000", "value2": None, "values": []}]}


async def test_saving_a_query_commits_the_query_and_its_first_version(released):
    async with running_app(engine=released.engine, settings=Settings(_env_file=None)) as client:
        response = await client.post(f"{BASE}/saved-queries", headers=RILEY,
                                     json={"product_code": "syn_loadable", "name": "High volume", "spec": SPEC})
        assert response.status_code == 200, response.text
    assert committed(released.engine, "SELECT owner_id, product_code FROM saved_queries") == [("dev-requester", "syn_loadable")]
    assert committed(released.engine, "SELECT version, name, created_by FROM saved_query_versions") == [
        (1, "High volume", "dev-requester")]


async def test_editing_a_saved_query_commits_the_next_version(released):
    async with running_app(engine=released.engine, settings=Settings(_env_file=None)) as client:
        saved = (await client.post(f"{BASE}/saved-queries", headers=RILEY,
                                   json={"product_code": "syn_loadable", "name": "High volume", "spec": SPEC})).json()
        response = await client.post(f"{BASE}/saved-queries/{saved['id']}/versions", headers=RILEY,
                                     json={"name": "Higher volume", "spec": SPEC})
        assert response.status_code == 200, response.text
    assert committed(released.engine, "SELECT version, name FROM saved_query_versions ORDER BY version") == [
        (1, "High volume"), (2, "Higher volume")]


async def test_archiving_commits_the_event(released):
    async with running_app(engine=released.engine, settings=Settings(_env_file=None)) as client:
        saved = (await client.post(f"{BASE}/saved-queries", headers=RILEY,
                                   json={"product_code": "syn_loadable", "name": "High volume", "spec": SPEC})).json()
        assert (await client.post(f"{BASE}/saved-queries/{saved['id']}/archive", headers=RILEY)).status_code == 200
    assert committed(released.engine, "SELECT event, by FROM saved_query_events") == [("archived", "dev-requester")]
    assert committed(released.engine, "SELECT archived FROM saved_query_current") == [(True,)]


async def test_running_a_saved_query_commits_a_run_that_names_it(released):
    async with running_app(engine=released.engine, settings=Settings(_env_file=None)) as client:
        saved = (await client.post(f"{BASE}/saved-queries", headers=RILEY,
                                   json={"product_code": "syn_loadable", "name": "High volume", "spec": SPEC})).json()
        response = await client.post(f"{BASE}/saved-queries/{saved['id']}/run", headers=RILEY, json={})
        assert response.status_code == 200, response.text
    assert committed(released.engine, "SELECT saved_query_version, rows_matched FROM query_runs") == [(1, 3)]


async def test_a_json_download_commits_its_run(released):  # phase 7.34, T1
    async with running_app(engine=released.engine, settings=Settings(_env_file=None)) as client:
        assert (await client.get(f"{BASE}/products/syn_loadable/download.json", headers=RILEY)).status_code == 200
    assert committed(released.engine, "SELECT kind, rows_returned FROM query_runs") == [("json", 150)]


async def _saved_with_key(client) -> tuple[str, dict]:
    saved = (await client.post(f"{BASE}/saved-queries", headers=RILEY,
                               json={"product_code": "syn_loadable", "name": "High volume", "spec": SPEC})).json()
    made = await client.post(f"{BASE}/saved-queries/{saved['id']}/api-keys", headers=RILEY, json={"label": "Risk"})
    assert made.status_code == 200, made.text
    return saved["id"], made.json()


async def test_creating_an_api_key_commits_the_key_and_its_created_event(released):  # phase 7.34, T2
    async with running_app(engine=released.engine, settings=Settings(_env_file=None)) as client:
        await _saved_with_key(client)
    assert committed(released.engine, "SELECT owner_id, label FROM api_keys") == [("dev-requester", "Risk")]
    assert committed(released.engine, "SELECT event FROM api_key_events") == [("created",)]


async def test_revoking_an_api_key_commits_the_event(released):
    async with running_app(engine=released.engine, settings=Settings(_env_file=None)) as client:
        _, made = await _saved_with_key(client)
        assert (await client.post(f"{BASE}/api-keys/{made['id']}/revoke", headers=RILEY)).status_code == 200
    assert committed(released.engine, "SELECT revoked FROM api_key_current") == [(True,)]


async def test_an_api_call_commits_its_run_naming_the_key(released):
    async with running_app(engine=released.engine, settings=Settings(_env_file=None)) as client:
        q, made = await _saved_with_key(client)
        response = await client.get(f"/api/market/v1/saved-queries/{q}/data", headers={"X-Api-Key": made["key"]})
        assert response.status_code == 200, response.text
    assert committed(released.engine, "SELECT kind, rows_returned, api_key_id::text FROM query_runs") == [("json", 3, made["id"])]


async def test_starting_over_commits_the_rejection(released):
    async with running_app(engine=released.engine, settings=Settings(_env_file=None)) as client:
        proposal = (await client.post(f"{BASE}/products/syn_loadable/query/propose", headers=RILEY,
                                      json={"request": "all rows"})).json()["proposal_id"]
        response = await client.post(f"{BASE}/products/syn_loadable/query/proposals/{proposal}/reject", headers=RILEY)
        assert response.status_code == 200, response.text
    assert committed(released.engine, "SELECT status FROM proposals WHERE kind = 'query_spec'") == [("rejected",)]
    assert committed(released.engine, "SELECT role, decision, decided_by, note FROM approvals WHERE proposal_id IN "
                                      "(SELECT id FROM proposals WHERE kind = 'query_spec')") == [
        ("requester", "rejected", "dev-requester", "started over")]
