"""A saved query as an API (phase 7.34, T2; plan docs/plans/phase-7.34.md, assumptions 5 to 16). The owner of a saved query creates
a key (shown once; only its SHA-256 is stored), lists and revokes their keys. GET /api/market/v1/saved-queries/{id}/data with
X-Api-Key runs the saved query's latest version as the key's user, entitlement asked on every call, one query_runs row per call
naming the key by id. The key's text is in no table and no log record."""

from __future__ import annotations

import csv
import hashlib
import io
import logging
import re

import pytest
from sqlalchemy import text

from core.steps.audit import audit_rows
from ports.config import Settings
from tests.conftest import running_app
from tests.test_api_consumer_formats import as_text
from tests.test_api_consumer_query import BASE, OWNER, RILEY, client, make_world, restricted, world  # noqa: F401
from tests.test_api_saved_queries import SAVED, plant, saved

pytestmark = pytest.mark.anyio
API = "/api/market/v1/saved-queries"


async def create(client, q, label="Risk system", headers=RILEY) -> dict:
    response = await client.post(f"{SAVED}/{q}/api-keys", headers=headers, json={"label": label})
    assert response.status_code == 200, response.text
    return response.json()


async def call(client, q, key, fmt=None):
    headers = {} if key is None else {"X-Api-Key": key}
    return await client.get(f"{API}/{q}/data" + (f"?format={fmt}" if fmt else ""), headers=headers)


def api_runs(session) -> list[tuple]:
    return [tuple(r) for r in session.execute(text(
        "SELECT user_id, kind, saved_query_id::text, saved_query_version, api_key_id::text, rows_returned FROM query_runs "
        "WHERE api_key_id IS NOT NULL ORDER BY created_at"))]


async def test_create_shows_the_key_once_and_stores_only_its_sha256(world, client, db_session):
    q = (await saved(client))["id"]
    made = await create(client, q)
    assert made["outcome"] == "api_key_created" and made["label"] == "Risk system"
    assert re.fullmatch(r"[A-Za-z0-9_-]{43,}", made["key"])  # at least 32 random bytes, URL-safe
    stored = db_session.execute(text("SELECT key_hash, owner_id, saved_query_id::text FROM api_keys")).one()
    assert tuple(stored) == (hashlib.sha256(made["key"].encode()).hexdigest(), "dev-requester", q)
    listed = (await client.get(f"{SAVED}/{q}/api-keys", headers=RILEY)).json()
    assert listed["outcome"] == "api_keys_listed"
    [one] = listed["keys"]
    assert (one["id"], one["label"], one["revoked"], one["last_used_at"]) == (made["id"], "Risk system", False, None)
    assert made["key"] not in str(listed) and "key" not in one and "key_hash" not in one


async def test_the_api_gives_the_same_rows_as_the_in_app_run_in_each_format(world, client, db_session):
    q = (await saved(client))["id"]
    in_app = (await client.post(f"{SAVED}/{q}/run", headers=RILEY, json={})).json()
    expected = [in_app["page"]["columns"]] + [["" if v is None else str(v) for v in r] for r in in_app["page"]["rows"]]
    key = (await create(client, q))["key"]
    as_json = await call(client, q, key)  # json is the default; no X-Dev-User header is sent
    assert as_json.status_code == 200, as_json.text
    assert [list(r.keys()) for r in as_json.json()][0] == expected[0]
    assert [[str(v) for v in r.values()] for r in as_json.json()] == expected[1:]
    as_csv = await call(client, q, key, "csv")
    assert list(csv.reader(io.StringIO(as_csv.text))) == expected
    assert as_text((await call(client, q, key, "txt")).text) == expected
    made = db_session.execute(text("SELECT id::text FROM api_keys")).scalar_one()
    assert api_runs(db_session) == [("dev-requester", kind, q, 1, made, 3) for kind in ("json", "csv", "txt")]


async def test_each_call_is_one_audit_row_naming_the_key_by_id_and_the_user(world, client, db_session):
    q = (await saved(client))["id"]
    made = await create(client, q)
    await call(client, q, made["key"])
    month = db_session.execute(text("SELECT to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM') FROM query_runs")).scalar_one()
    [row] = [r for r in audit_rows(db_session, month=month) if r.kind == "query"]
    assert row.who == "dev-requester" and row.decision == "downloaded" and f"API key {made['id']}" in row.summary
    assert made["key"] not in row.summary
    listed = (await client.get(f"{SAVED}/{q}/api-keys", headers=RILEY)).json()["keys"]
    assert listed[0]["last_used_at"] is not None


async def test_revoked_unknown_and_missing_keys_get_the_same_401_and_record_nothing(world, client, db_session):
    q = (await saved(client))["id"]
    made = await create(client, q)
    revoked = await client.post(f"{BASE}/api-keys/{made['id']}/revoke", headers=RILEY)
    assert revoked.status_code == 200 and revoked.json()["outcome"] == "api_key_revoked"
    answers = [await call(client, q, made["key"]), await call(client, q, "x" * 43), await call(client, q, None),
               await call(client, q, "")]
    assert {a.status_code for a in answers} == {401}
    assert {str(a.json()) for a in answers} == {str({"detail": {"outcome": "key_invalid"}})}
    assert api_runs(db_session) == []
    again = await client.post(f"{BASE}/api-keys/{made['id']}/revoke", headers=RILEY)
    assert again.status_code == 409 and again.json()["detail"]["outcome"] == "already_revoked"


async def test_a_key_of_another_saved_query_is_403_not_your_query(world, client, db_session):
    first = (await saved(client))["id"]
    second = (await saved(client, name="Another"))["id"]
    key = (await create(client, first))["key"]
    refused = await call(client, second, key)
    assert refused.status_code == 403 and refused.json()["detail"] == {"outcome": "not_your_query"}
    assert api_runs(db_session) == []


async def test_only_the_owner_creates_lists_or_revokes_and_another_persons_is_not_found(world, client):
    q = (await saved(client))["id"]
    made = await create(client, q)
    assert (await client.post(f"{SAVED}/{q}/api-keys", headers=OWNER, json={"label": "x"})).status_code == 404
    assert (await client.get(f"{SAVED}/{q}/api-keys", headers=OWNER)).status_code == 404
    assert (await client.post(f"{BASE}/api-keys/{made['id']}/revoke", headers=OWNER)).status_code == 404
    bad = await client.post(f"{SAVED}/{q}/api-keys", headers=RILEY, json={"label": "  "})
    assert bad.status_code == 422


async def test_losing_entitlement_refuses_the_next_call(restricted, client, db_session):
    from core.repositories.grants import ProductGrantRepository
    from core.repositories.products import ProductRepository

    product = ProductRepository(db_session).get_by_code("syn_restricted")
    grants = ProductGrantRepository(db_session)
    grants.record(product_id=product.id, subject_type="user", subject="dev-requester", action="grant", decided_by="dev-operator")
    db_session.commit()
    q = (await saved(client, code="syn_restricted"))["id"]
    key = (await create(client, q))["key"]
    assert (await call(client, q, key)).status_code == 200
    grants.record(product_id=product.id, subject_type="user", subject="dev-requester", action="revoke", decided_by="dev-operator")
    db_session.commit()
    refused = await call(client, q, key)
    assert refused.status_code == 403 and refused.json()["detail"]["outcome"] == "not_entitled"
    assert len(api_runs(db_session)) == 1


async def test_an_archived_saved_query_is_refused_and_gets_no_new_key(world, client, db_session):
    q = (await saved(client))["id"]
    key = (await create(client, q))["key"]
    assert (await client.post(f"{SAVED}/{q}/archive", headers=RILEY)).status_code == 200
    refused = await call(client, q, key)
    assert refused.status_code == 409 and refused.json()["detail"] == {"outcome": "query_archived"}
    assert (await client.post(f"{SAVED}/{q}/api-keys", headers=RILEY, json={"label": "x"})).status_code == 409
    assert api_runs(db_session) == []


async def test_a_removed_column_is_columns_removed_on_the_api_too(world, client, db_session):
    q = plant(db_session, {"columns": ["instrument_id", "ghost"], "filters": [], "sort": []})
    key = (await create(client, q))["key"]
    refused = await call(client, q, key)
    assert refused.status_code == 409 and refused.json()["detail"]["outcome"] == "columns_removed"


async def test_a_call_over_the_limit_is_too_many_rows(world, migrated_engine, db_session):
    world.session.commit()
    async with running_app(engine=migrated_engine, settings=Settings(_env_file=None, query_max_rows=2), session=world.session) as small:
        q = (await saved(small))["id"]
        key = (await create(small, q))["key"]
        refused = await call(small, q, key)
        assert refused.status_code == 413
        assert refused.json()["detail"] == {"outcome": "too_many_rows", "matches": 3, "limit": 2}
    assert api_runs(db_session) == []


async def test_two_keys_of_one_query_work_and_are_revoked_independently(world, client, db_session):
    q = (await saved(client))["id"]
    one, two = await create(client, q, label="One"), await create(client, q, label="Two")
    assert one["key"] != two["key"]
    assert (await call(client, q, one["key"])).status_code == 200
    await client.post(f"{BASE}/api-keys/{one['id']}/revoke", headers=RILEY)
    assert (await call(client, q, one["key"])).status_code == 401
    assert (await call(client, q, two["key"])).status_code == 200
    keys = {k["label"]: k for k in (await client.get(f"{SAVED}/{q}/api-keys", headers=RILEY)).json()["keys"]}
    assert (keys["One"]["revoked"], keys["Two"]["revoked"]) == (True, False)
    assert [r[4] for r in api_runs(db_session)] == [one["id"], two["id"]]


async def test_the_keys_text_is_in_no_table_and_no_log_record(world, client, db_session, caplog):
    caplog.set_level(logging.DEBUG)
    q = (await saved(client))["id"]
    made = await create(client, q)
    secret = made["key"]
    await call(client, q, secret)
    await call(client, q, secret, "txt")
    await client.post(f"{BASE}/api-keys/{made['id']}/revoke", headers=RILEY)
    await call(client, q, secret)  # refused: 401
    await call(client, "00000000-0000-0000-0000-000000000001", secret)
    assert caplog.records  # the app did log; none of it holds the key
    for record in caplog.records:
        assert secret not in record.getMessage() and secret not in str(record.args) and secret not in str(record.__dict__)
    tables = db_session.execute(text(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'"
    )).scalars().all()
    assert "api_keys" in tables
    holding = [t for t in tables if db_session.execute(text(f'SELECT count(*) FROM "{t}" x WHERE x::text LIKE :k'),
                                                       {"k": f"%{secret}%"}).scalar_one()]
    assert holding == []


async def test_the_api_needs_no_dev_identity_and_an_unknown_saved_query_is_key_invalid(world, client):
    q = (await saved(client))["id"]
    key = (await create(client, q))["key"]
    assert (await client.get(f"{API}/{q}/data", headers={"X-Api-Key": key, "X-Dev-User": "dev-data-owner"})).status_code == 200
    refused = await call(client, "00000000-0000-0000-0000-000000000001", key)
    assert refused.status_code == 403 and refused.json()["detail"] == {"outcome": "not_your_query"}
    assert (await call(client, q, key, "xlsx")).status_code == 422
