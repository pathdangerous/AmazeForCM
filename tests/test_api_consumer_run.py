"""Run and deliver (phase 7.27, T3; plan docs/plans/phase-7.27.md, sections 4, 5 and 7): the whole table and a query's result go
through the same compiler; a result is paged against the load it was run on; CSV and XLSX come in the product's column order; every
run is a query_runs row. Entitlement is checked on every call, never remembered from an earlier one.
"""

from __future__ import annotations

import csv
import io

import pytest
from openpyxl import load_workbook
from sqlalchemy import text

from core.repositories.loads import LoadRepository
from core.repositories.standard_records import StandardRecordRepository
from ports.config import Settings
from tests.configured import VOLUME_HEADER, volume_csv
from tests.conftest import running_app
from tests.stand_in_agents import FixedProvider
from tests.test_api_consumer_query import (BASE, OWNER, RILEY, client, count, deliver, make_world, restricted, use_provider,  # noqa: F401
                                           world)

pytestmark = pytest.mark.anyio
URL = f"{BASE}/products/syn_loadable"
ALL = {"columns": ["instrument_id", "price_date", "volume"], "filters": [], "sort": []}
BIG = {"columns": ["instrument_id", "volume"], "sort": [],
       "filters": [{"column": "volume", "op": ">", "value": "100000", "value2": None, "values": []}]}


async def run(client, spec, headers=RILEY, **more):
    return await client.post(f"{URL}/query/runs", headers=headers, json={"spec": spec, **more})


def runs(session) -> list[tuple]:
    return [tuple(r) for r in session.execute(text(
        "SELECT user_id, product_code, kind, rows_matched, rows_returned, edited, saved_query_id FROM query_runs ORDER BY created_at"))]


# ---------------------------------------------------------------- a result

async def test_a_query_gives_its_rows_the_count_the_release_it_ran_on_and_one_run_row(world, client, db_session):
    response = await run(client, BIG)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == "query_result" and body["rows_matched"] == 3 and body["rows_total"] == 150
    assert body["page"]["keys"] == ["instrument_id", "volume"] and len(body["page"]["columns"]) == 2
    assert [r[0] for r in body["page"]["rows"]] == ["syn-0001", "syn-0002", "syn-0003"]
    assert (body["page"]["offset"], body["dropped"]) == (0, [])
    load = LoadRepository(db_session).latest_released(world.feed.id)
    assert body["as_of"]["load_id"] == str(load.id) and body["as_of"]["released_at"]
    assert runs(db_session) == [("dev-requester", "syn_loadable", "view", 3, 3, False, None)]
    row = db_session.execute(text("SELECT load_id, spec_hash, ms, spec -> 'columns' FROM query_runs")).one()
    assert (str(row[0]), len(row[1]), row[2] >= 0, row[3]) == (str(load.id), 64, True, ["instrument_id", "volume"])


async def test_the_whole_table_pages_and_a_page_is_cut_to_the_limit(world, client):
    body = (await run(client, ALL)).json()
    assert body["rows_matched"] == 150 and len(body["page"]["rows"]) == 50 and body["page"]["limit"] == 50
    two = await client.get(f"{BASE}/query/runs/{body['run_id']}/page?offset=50&limit=50", headers=RILEY)
    assert two.status_code == 200 and two.json()["page"]["rows"][0][0] == "syn-0051" and two.json()["rows_matched"] == 150
    last = (await client.get(f"{BASE}/query/runs/{body['run_id']}/page?offset=140&limit=1000", headers=RILEY)).json()["page"]
    assert (len(last["rows"]), last["limit"]) == (10, Settings(_env_file=None).query_page_max)
    beyond = (await client.get(f"{BASE}/query/runs/{body['run_id']}/page?offset=500", headers=RILEY)).json()["page"]
    assert beyond["rows"] == []


async def test_paging_a_run_reads_the_load_it_was_run_on_even_after_a_newer_release(world, client, db_session):
    first = (await run(client, ALL)).json()
    newer = VOLUME_HEADER + "".join(f"new-{n:04d},2026-11-03,1000\n" for n in range(1, 151))
    assert deliver(world, newer).run.load.status == "released"
    again = (await run(client, ALL)).json()
    assert again["page"]["rows"][0][0] == "new-0001" and again["as_of"]["load_id"] != first["as_of"]["load_id"]
    page = (await client.get(f"{BASE}/query/runs/{first['run_id']}/page?offset=50", headers=RILEY)).json()
    assert page["page"]["rows"][0][0] == "syn-0051" and page["as_of"]["load_id"] == first["as_of"]["load_id"]


async def test_a_run_of_someone_elses_is_not_found(world, client):
    body = (await run(client, ALL)).json()
    for tail in ("page", "download.csv", "download.xlsx"):
        assert (await client.get(f"{BASE}/query/runs/{body['run_id']}/{tail}", headers=OWNER)).status_code == 404
    assert (await client.get(f"{BASE}/query/runs/00000000-0000-0000-0000-000000000001/page", headers=RILEY)).status_code == 404


# ---------------------------------------------------------------- refusals are typed and record nothing

@pytest.mark.parametrize("spec, status, outcome", [
    ({**ALL, "columns": ["instrument_id", "ghost"]}, 422, "unknown_column"),
    ({**ALL, "filters": [{"column": "instrument_id", "op": ">", "value": "1", "value2": None, "values": []}]}, 422,
     "bad_operator_for_type"),
    ({**ALL, "filters": [{"column": "volume", "op": ">", "value": "lots", "value2": None, "values": []}]}, 422, "bad_value"),
    ({**ALL, "columns": []}, 422, "bad_spec"),
])
async def test_a_spec_the_compiler_refuses_is_422_with_its_outcome_and_no_run(world, client, db_session, spec, status, outcome):
    response = await run(client, spec)
    assert response.status_code == status and response.json()["detail"]["outcome"] == outcome
    assert runs(db_session) == []


async def test_a_restricted_product_refuses_a_run_a_page_and_a_download_once_access_is_revoked(restricted, client, db_session):
    from core.repositories.grants import ProductGrantRepository
    from core.repositories.products import ProductRepository

    url = f"{BASE}/products/syn_restricted"
    assert (await client.post(f"{url}/query/runs", headers=RILEY, json={"spec": ALL})).status_code == 403
    product = ProductRepository(db_session).get_by_code("syn_restricted")
    grants = ProductGrantRepository(db_session)
    grants.record(product_id=product.id, subject_type="user", subject="dev-requester", action="grant", decided_by="dev-operator")
    db_session.commit()  # (a read endpoint rolls the test's shared session back to its last commit)
    ok = await client.post(f"{url}/query/runs", headers=RILEY, json={"spec": ALL})
    assert ok.status_code == 200, ok.text
    run_id = ok.json()["run_id"]
    grants.record(product_id=product.id, subject_type="user", subject="dev-requester", action="revoke", decided_by="dev-operator")
    db_session.commit()
    for tail in ("page", "download.csv", "download.xlsx"):
        refused = await client.get(f"{BASE}/query/runs/{run_id}/{tail}", headers=RILEY)
        assert refused.status_code == 403 and refused.json()["detail"]["outcome"] == "not_entitled", tail
    assert (await client.get(f"{url}/download.csv", headers=RILEY)).status_code == 403
    assert len(runs(db_session)) == 1  # only the first run happened


async def test_nothing_released_and_unknown_products_are_404_with_their_outcome(world, client, make_product):
    make_product("demo_empty")
    empty = await client.post(f"{BASE}/products/demo_empty/query/runs", headers=RILEY, json={"spec": {**ALL, "columns": ["close_price"]}})
    assert empty.status_code == 404 and empty.json()["detail"] == {"outcome": "no_released_data"}
    unknown = await client.post(f"{BASE}/products/nope/query/runs", headers=RILEY, json={"spec": ALL})
    assert unknown.status_code == 404 and unknown.json()["detail"]["outcome"] == "product_not_found"


# ---------------------------------------------------------------- downloads

def golden(session, world):
    """The released load's rows read straight from the repository, as the download is expected to write them."""
    page_columns = ["instrument_id", "price_date", "volume"]
    load = LoadRepository(session).latest_released(world.feed.id)
    rows = [[r.values.get(k) for k in page_columns] for r in StandardRecordRepository(session).iter_for_load(load.id)]
    return page_columns, rows


async def test_the_whole_table_download_is_the_same_bytes_as_the_rows_of_the_release(world, client, db_session):
    response = await client.get(f"{URL}/download.csv", headers=RILEY)
    assert response.status_code == 200 and response.headers["content-disposition"] == 'attachment; filename="syn_loadable.csv"'
    got = list(csv.reader(io.StringIO(response.text)))
    page = (await client.get(URL, headers=RILEY)).json()
    _, rows = golden(db_session, world)
    assert got[0] == [d["label"] for d in page["dictionary"]]
    assert got[1:] == [["" if v is None else str(v) for v in r] for r in rows] and len(got) == 151
    assert runs(db_session)[-1] == ("dev-requester", "syn_loadable", "csv", 150, 150, False, None)


async def test_a_query_downloads_its_rows_in_the_products_column_order(world, client, db_session):
    run_id = (await run(client, {**BIG, "columns": ["volume", "instrument_id"]})).json()["run_id"]
    got = list(csv.reader(io.StringIO((await client.get(f"{BASE}/query/runs/{run_id}/download.csv", headers=RILEY)).text)))
    assert len(got) == 4 and got[1] == ["syn-0001", "200000"]  # instrument_id first: the product's order, not the chips'
    assert runs(db_session)[-1][2:5] == ("csv", 3, 3)


async def test_the_excel_download_has_typed_cells_and_the_same_rows(world, client):
    response = await client.get(f"{URL}/download.xlsx", headers=RILEY)
    assert response.status_code == 200
    sheet = load_workbook(io.BytesIO(response.content)).active
    rows = list(sheet.iter_rows(values_only=True))
    assert len(rows) == 151 and rows[1][0] == "syn-0001" and rows[1][2] == 200000 and rows[0][0]
    assert str(rows[1][1]).startswith("2026-11-02")  # a date cell


async def test_a_download_larger_than_the_limit_is_refused_and_records_nothing(world, migrated_engine, db_session):
    settings = Settings(_env_file=None, query_max_rows=100)
    world.session.commit()
    async with running_app(engine=migrated_engine, settings=settings, session=world.session) as small:
        refused = await small.get(f"{URL}/download.csv", headers=RILEY)
        assert refused.status_code == 413
        assert refused.json()["detail"] == {"outcome": "too_many_rows", "matches": 150, "limit": 100}
        ok = await small.post(f"{URL}/query/runs", headers=RILEY, json={"spec": ALL})  # a page of a big table is fine
        assert ok.status_code == 200
        assert (await small.get(f"{BASE}/query/runs/{ok.json()['run_id']}/download.xlsx", headers=RILEY)).status_code == 413
    assert [r[2] for r in runs(db_session)] == ["view"]


async def test_a_query_that_runs_too_long_is_408_and_records_nothing(world, client, db_session, monkeypatch):
    from core.steps import query_run

    def too_slow(*args, **kwargs):
        raise query_run.QueryTimedOut()

    monkeypatch.setattr(query_run, "execute_compiled", too_slow)
    response = await run(client, ALL)
    assert response.status_code == 408 and response.json()["detail"] == {"outcome": "timed_out", "seconds": 20}
    assert runs(db_session) == []


# ---------------------------------------------------------------- the proposal is confirmed, or edited, when it runs

async def propose(client, request="Volume above 100000: instrument id, volume") -> dict:
    response = await client.post(f"{URL}/query/propose", headers=RILEY, json={"request": request})
    assert response.status_code == 200, response.text
    return response.json()


def decision(session, proposal_id):
    return session.execute(text("SELECT decision, note, decided_by FROM approvals WHERE proposal_id = :p"),
                           {"p": proposal_id}).all()


async def test_running_the_proposed_spec_approves_the_proposal_and_runs_nothing_before_that(world, client, db_session):
    proposed = await propose(client)
    assert runs(db_session) == []  # a proposal runs nothing
    response = await run(client, proposed["spec"], proposal_id=proposed["proposal_id"])
    assert response.status_code == 200 and response.json()["rows_matched"] == 3
    assert [tuple(d) for d in decision(db_session, proposed["proposal_id"])] == [("approved", None, "dev-requester")]
    assert db_session.execute(text("SELECT status FROM proposals WHERE id = :p"), {"p": proposed["proposal_id"]}).scalar_one() == "approved"
    row = db_session.execute(text("SELECT edited, proposal_id, proposed_spec_hash = spec_hash FROM query_runs")).one()
    assert (row[0], str(row[1]), row[2]) == (False, proposed["proposal_id"], True)


async def test_running_an_edited_spec_approves_with_edited_and_keeps_both_hashes(world, client, db_session):
    proposed = await propose(client)
    edited = {**proposed["spec"], "filters": [{**proposed["spec"]["filters"][0], "value": "999"}]}
    response = await run(client, edited, proposal_id=proposed["proposal_id"])
    assert response.status_code == 200 and response.json()["rows_matched"] == 150  # every volume is above 999
    assert [tuple(d) for d in decision(db_session, proposed["proposal_id"])] == [("approved", "edited", "dev-requester")]
    row = db_session.execute(text("SELECT edited, proposed_spec_hash <> spec_hash FROM query_runs")).one()
    assert tuple(row) == (True, True)


async def test_a_proposal_that_was_started_over_cannot_be_run_and_one_of_someone_elses_is_not_found(world, client, db_session):
    proposed = await propose(client)
    await client.post(f"{URL}/query/proposals/{proposed['proposal_id']}/reject", headers=RILEY)
    again = await run(client, proposed["spec"], proposal_id=proposed["proposal_id"])
    assert again.status_code == 409 and runs(db_session) == []
    missing = await run(client, ALL, proposal_id="00000000-0000-0000-0000-000000000001")
    assert missing.status_code == 404


async def test_a_run_by_hand_needs_no_proposal(world, client, db_session):
    assert (await run(client, ALL)).status_code == 200
    assert db_session.execute(text("SELECT proposal_id, proposed_spec_hash, edited FROM query_runs")).one() == (None, None, False)


async def test_a_backend_user_who_is_entitled_may_run_by_hand_but_not_with_a_proposal(world, client):
    assert (await run(client, ALL, headers=OWNER)).status_code == 200
    proposed = await propose(client)
    assert (await run(client, ALL, headers=OWNER, proposal_id=proposed["proposal_id"])).status_code in (403, 404)


async def test_the_model_is_not_involved_in_a_run(world, client):
    provider = use_provider(FixedProvider({"spec": ALL, "notes": []}))
    assert (await run(client, ALL)).status_code == 200
    assert (await client.get(f"{URL}/download.csv", headers=RILEY)).status_code == 200
    assert provider.calls == 0
