"""My saved queries (phase 7.27, T4; plan docs/plans/phase-7.27.md, assumptions 11 to 14): a user's own, versioned, never deleted.
Run gives the latest released data; Edit makes a new version; Archive hides it. A column that left the product is said, and the
query runs without it only after the user confirms.
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from tests.configured import VOLUME_HEADER
from tests.test_api_consumer_query import (BASE, OWNER, RILEY, client, count, deliver, make_world, restricted, world)  # noqa: F401

pytestmark = pytest.mark.anyio
SAVED = f"{BASE}/saved-queries"
BIG = {"columns": ["instrument_id", "volume"], "sort": [],
       "filters": [{"column": "volume", "op": ">", "value": "100000", "value2": None, "values": []}]}


async def save(client, name="US tech high P/E", spec=BIG, code="syn_loadable", headers=RILEY, **more):
    return await client.post(SAVED, headers=headers, json={"product_code": code, "name": name, "spec": spec, **more})


async def saved(client, **kw) -> dict:
    response = await save(client, **kw)
    assert response.status_code == 200, response.text
    return response.json()


def plant(session, spec, *, name="Planted", code="syn_loadable", owner="dev-requester") -> str:
    """A saved query written straight to the tables: what an older version of the product would have left behind."""
    q = session.execute(text("INSERT INTO saved_queries (owner_id, product_id, product_code) VALUES (:o, gen_random_uuid(), :c) "
                             "RETURNING id"), {"o": owner, "c": code}).scalar_one()
    session.execute(text("INSERT INTO saved_query_versions (saved_query_id, version, name, spec, spec_hash, created_by, labels) "
                         "VALUES (:q, 1, :n, CAST(:s AS jsonb), :h, :o, CAST(:l AS jsonb))"),
                    {"q": q, "n": name, "s": json.dumps(spec), "h": "e" * 64, "o": owner, "l": json.dumps({"ghost": "Ghost ratio"})})
    session.commit()  # (a read endpoint rolls the test's shared session back to its last commit)
    return str(q)


# ---------------------------------------------------------------- save, list, edit, archive

async def test_a_saved_query_starts_at_version_1_and_is_listed_with_what_it_asks_for(world, client, db_session):
    body = await saved(client)
    assert (body["outcome"], body["name"], body["version"], body["product_code"], body["status"]) == (
        "saved_query", "US tech high P/E", 1, "syn_loadable", "ok")
    assert body["asks_for"] == "2 columns · 1 filter" and body["spec"]["columns"] == ["instrument_id", "volume"]
    assert db_session.execute(text("SELECT owner_id, product_code FROM saved_queries")).one() == ("dev-requester", "syn_loadable")
    listed = (await client.get(SAVED, headers=RILEY)).json()
    assert [(q["id"], q["name"], q["version"], q["last_run_at"]) for q in listed] == [(body["id"], "US tech high P/E", 1, None)]


async def test_the_list_is_the_users_own_newest_first_and_without_archived_ones(world, client):
    first = await saved(client, name="First")
    second = await saved(client, name="Second")
    assert [q["name"] for q in (await client.get(SAVED, headers=RILEY)).json()] == ["Second", "First"]
    assert (await client.get(SAVED, headers=OWNER)).json() == []  # another person's list is empty, not forbidden
    await client.post(f"{SAVED}/{first['id']}/archive", headers=RILEY)
    assert [q["name"] for q in (await client.get(SAVED, headers=RILEY)).json()] == ["Second"]
    assert second["id"]


async def test_saving_needs_a_name_and_a_spec_the_compiler_accepts_and_access_to_the_product(world, restricted, client, db_session):
    assert (await save(client, name="")).status_code == 422
    assert (await save(client, name="x" * 81)).status_code == 422
    refused = await save(client, spec={**BIG, "columns": ["ghost"]})
    assert refused.status_code == 422 and refused.json()["detail"]["outcome"] == "unknown_column"
    no_access = await save(client, code="syn_restricted")
    assert no_access.status_code == 403 and no_access.json()["detail"]["outcome"] == "not_entitled"
    assert (await save(client, code="nope")).status_code == 404
    assert count(db_session, "saved_queries") == 0


async def test_editing_makes_a_new_version_and_the_old_one_is_kept(world, client, db_session):
    first = await saved(client)
    edited = {**BIG, "filters": [{**BIG["filters"][0], "value": "999"}]}
    response = await client.post(f"{SAVED}/{first['id']}/versions", headers=RILEY, json={"name": "Renamed", "spec": edited})
    assert response.status_code == 200, response.text
    assert (response.json()["version"], response.json()["name"], response.json()["id"]) == (2, "Renamed", first["id"])
    versions = db_session.execute(text("SELECT version, name, spec -> 'filters' -> 0 ->> 'value' FROM saved_query_versions "
                                       "ORDER BY version")).all()
    assert [tuple(v) for v in versions] == [(1, "US tech high P/E", "100000"), (2, "Renamed", "999")]
    assert [q["version"] for q in (await client.get(SAVED, headers=RILEY)).json()] == [2]


async def test_only_the_owner_edits_or_archives_and_a_foreign_id_is_not_found(world, client):
    mine = await saved(client)
    for tail, body in (("versions", {"name": "x", "spec": BIG}), ("archive", None), ("run", {})):
        response = await client.post(f"{SAVED}/{mine['id']}/{tail}", headers=OWNER, json=body)
        assert response.status_code == 404, tail
    assert (await client.post(f"{SAVED}/00000000-0000-0000-0000-000000000001/archive", headers=RILEY)).status_code == 404


async def test_archiving_hides_it_records_who_and_it_cannot_be_run_edited_or_archived_again(world, client, db_session):
    q = await saved(client)
    done = await client.post(f"{SAVED}/{q['id']}/archive", headers=RILEY)
    assert done.status_code == 200 and done.json() == {"outcome": "archived"}
    assert db_session.execute(text("SELECT event, by FROM saved_query_events")).one() == ("archived", "dev-requester")
    assert db_session.execute(text("SELECT count(*) FROM saved_query_versions")).scalar_one() == 1  # nothing is deleted
    for tail, body in (("archive", None), ("run", {}), ("versions", {"name": "x", "spec": BIG})):
        assert (await client.post(f"{SAVED}/{q['id']}/{tail}", headers=RILEY, json=body)).status_code == 409, tail


# ---------------------------------------------------------------- run: the latest released data

async def test_run_gives_the_latest_released_data_and_records_which_saved_version(world, client, db_session):
    q = await saved(client)
    first = (await client.post(f"{SAVED}/{q['id']}/run", headers=RILEY, json={})).json()
    assert first["outcome"] == "query_result" and first["rows_matched"] == 3
    newer = VOLUME_HEADER + "".join(f"new-{n:04d},2026-11-03,{200000 if n <= 5 else 1000}\n" for n in range(1, 151))
    assert deliver(world, newer).run.load.status == "released"
    again = (await client.post(f"{SAVED}/{q['id']}/run", headers=RILEY, json={})).json()
    assert again["rows_matched"] == 5 and again["page"]["rows"][0][0] == "new-0001"
    assert again["as_of"]["load_id"] != first["as_of"]["load_id"]
    saved_id = db_session.execute(text("SELECT id FROM saved_queries")).scalar_one()
    assert str(saved_id) == q["id"]
    assert db_session.execute(text("SELECT saved_query_id, saved_query_version, kind FROM query_runs ORDER BY created_at")).all() == [
        (saved_id, 1, "view")] * 2
    assert [x["last_run_at"] is not None for x in (await client.get(SAVED, headers=RILEY)).json()] == [True]


async def test_a_run_uses_the_latest_version_not_the_first(world, client):
    q = await saved(client)
    await client.post(f"{SAVED}/{q['id']}/versions", headers=RILEY,
                      json={"name": "All", "spec": {**BIG, "filters": []}})
    assert (await client.post(f"{SAVED}/{q['id']}/run", headers=RILEY, json={})).json()["rows_matched"] == 150


# ---------------------------------------------------------------- a column that left the product

GHOST = {"columns": ["instrument_id", "ghost"], "sort": [{"column": "ghost", "direction": "desc"}],
         "filters": [{"column": "volume", "op": ">", "value": "100000", "value2": None, "values": []},
                     {"column": "ghost", "op": ">", "value": "5", "value2": None, "values": []}]}


async def test_a_column_that_left_the_product_is_said_and_nothing_runs_until_the_user_confirms(world, client, db_session):
    q = plant(db_session, GHOST)
    listed = (await client.get(SAVED, headers=RILEY)).json()
    assert [(x["status"], x["removed"]) for x in listed] == [("columns_removed", ["ghost"])]
    refused = await client.post(f"{SAVED}/{q}/run", headers=RILEY, json={})
    assert refused.status_code == 409
    assert refused.json()["detail"] == {"outcome": "columns_removed", "columns": [
        {"key": "ghost", "label": "Ghost ratio", "in_filter": True, "in_sort": True}]}
    assert count(db_session, "query_runs") == 0
    wrong = await client.post(f"{SAVED}/{q}/run", headers=RILEY, json={"drop": ["something_else"]})
    assert wrong.status_code == 409 and count(db_session, "query_runs") == 0


async def test_run_without_them_drops_the_column_its_filter_and_its_sort_and_says_so(world, client, db_session):
    q = plant(db_session, GHOST)
    response = await client.post(f"{SAVED}/{q}/run", headers=RILEY, json={"drop": ["ghost"]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["dropped"] == ["ghost"] and body["rows_matched"] == 3 and body["page"]["keys"] == ["instrument_id"]
    row = db_session.execute(text("SELECT dropped, saved_query_version, spec -> 'columns' FROM query_runs")).one()
    assert (row[0], row[1], row[2]) == (["ghost"], 1, ["instrument_id"])
    assert count(db_session, "saved_query_versions") == 1  # the saved version is unchanged: Edit makes a new one


async def test_when_no_column_is_left_nothing_runs(world, client, db_session):
    q = plant(db_session, {"columns": ["ghost"], "filters": [], "sort": []})
    response = await client.post(f"{SAVED}/{q}/run", headers=RILEY, json={"drop": ["ghost"]})
    assert response.status_code == 422 and response.json()["detail"]["outcome"] == "nothing_left"
    assert count(db_session, "query_runs") == 0


# ---------------------------------------------------------------- the product's own state

async def test_a_product_that_is_gone_is_said_and_the_query_can_still_be_archived(world, client, db_session):
    q = plant(db_session, BIG, code="vanished")
    assert [x["status"] for x in (await client.get(SAVED, headers=RILEY)).json()] == ["product_gone"]
    for call in (client.post(f"{SAVED}/{q}/run", headers=RILEY, json={}),
                 client.post(f"{SAVED}/{q}/versions", headers=RILEY, json={"name": "x", "spec": BIG})):
        response = await call
        assert response.status_code == 404 and response.json()["detail"]["outcome"] == "product_not_found"
    assert (await client.post(f"{SAVED}/{q}/archive", headers=RILEY)).status_code == 200


async def test_a_revoked_grant_shows_the_route_and_stops_the_run(restricted, client, db_session):
    from core.repositories.grants import ProductGrantRepository
    from core.repositories.products import ProductRepository

    product = ProductRepository(db_session).get_by_code("syn_restricted")
    grants = ProductGrantRepository(db_session)
    grants.record(product_id=product.id, subject_type="user", subject="dev-requester", action="grant", decided_by="dev-operator")
    db_session.commit()  # (a read endpoint rolls the test's shared session back to its last commit)
    q = await saved(client, code="syn_restricted")
    grants.record(product_id=product.id, subject_type="user", subject="dev-requester", action="revoke", decided_by="dev-operator")
    db_session.commit()
    [row] = (await client.get(SAVED, headers=RILEY)).json()
    assert row["status"] == "not_entitled" and row["route"] == "Ask Devon Owner for access to Syn restricted"
    response = await client.post(f"{SAVED}/{q['id']}/run", headers=RILEY, json={})
    assert response.status_code == 403 and response.json()["detail"]["outcome"] == "not_entitled"


async def test_a_product_with_nothing_released_says_so(world, client, db_session, make_product):
    make_product("demo_empty")
    q = plant(db_session, {"columns": ["close_price"], "filters": [], "sort": []}, code="demo_empty")
    assert [x["status"] for x in (await client.get(SAVED, headers=RILEY)).json()] == ["no_released_data"]
    assert (await client.post(f"{SAVED}/{q}/run", headers=RILEY, json={})).status_code == 404


async def test_deleting_the_feed_leaves_the_saved_query_and_the_runs(world, client, db_session):
    q = await saved(client)
    await client.post(f"{SAVED}/{q['id']}/run", headers=RILEY, json={})
    db_session.execute(text("SELECT amaze_delete_feed(:f, 'dev-operator', 'Synthetic: the demo is over.')"), {"f": world.feed.id})
    assert count(db_session, "saved_queries") == 1 and count(db_session, "query_runs") == 1
    assert [x["status"] for x in (await client.get(SAVED, headers=RILEY)).json()] == ["product_gone"]
