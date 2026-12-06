"""JSON and text downloads (phase 7.34, T1; plan docs/plans/phase-7.34.md, assumptions 1 to 4): beside CSV and Excel, the whole
table and a query run download as JSON (an array of objects keyed by the column labels, typed values) and as tab-separated text.
The same compiler, the same QUERY_MAX_ROWS, entitlement asked on every call, one query_runs row (the audit row) per file."""

from __future__ import annotations

import csv
import io
import json
from decimal import Decimal

import pytest
from sqlalchemy import text

from apps.api.routers.consumer_queries import json_writer, text_writer
from core.steps.audit import audit_rows
from ports.config import Settings
from tests.conftest import running_app
from tests.test_api_consumer_query import BASE, RILEY, client, make_world, restricted, world  # noqa: F401

pytestmark = pytest.mark.anyio
URL = f"{BASE}/products/syn_loadable"
BIG = {"columns": ["instrument_id", "volume"], "sort": [],
       "filters": [{"column": "volume", "op": ">", "value": "100000", "value2": None, "values": []}]}


def kinds(session) -> list[str]:
    return [r[0] for r in session.execute(text("SELECT kind FROM query_runs ORDER BY created_at"))]


def as_csv(body: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(body)))


def unescape(field: str) -> str:
    return field.replace("\\\\", "\0").replace("\\t", "\t").replace("\\n", "\n").replace("\\r", "\r").replace("\0", "\\")


def as_text(body: str) -> list[list[str]]:
    return [[unescape(f) for f in line.split("\t")] for line in body.split("\n") if line]


def json_as_csv(body: list[dict], header: list[str]) -> list[list[str]]:
    return [header] + [["" if r[h] is None else str(r[h]) for h in header] for r in body]


async def test_the_whole_table_as_json_and_text_has_the_rows_of_the_csv(world, client, db_session):
    rows = as_csv((await client.get(f"{URL}/download.csv", headers=RILEY)).text)
    as_json = await client.get(f"{URL}/download.json", headers=RILEY)
    assert as_json.status_code == 200, as_json.text
    assert as_json.headers["content-type"].startswith("application/json")
    assert as_json.headers["content-disposition"] == 'attachment; filename="syn_loadable.json"'
    assert json_as_csv(as_json.json(), rows[0]) == rows and len(rows) == 151
    as_txt = await client.get(f"{URL}/download.txt", headers=RILEY)
    assert as_txt.status_code == 200 and as_txt.headers["content-type"] == "text/plain; charset=utf-8"
    assert as_txt.headers["content-disposition"] == 'attachment; filename="syn_loadable.txt"'
    assert as_text(as_txt.text) == rows
    assert kinds(db_session) == ["csv", "json", "txt"]


async def test_a_run_downloads_the_same_rows_as_json_and_text_as_its_csv(world, client, db_session):
    run_id = (await client.post(f"{URL}/query/runs", headers=RILEY, json={"spec": BIG})).json()["run_id"]
    rows = as_csv((await client.get(f"{BASE}/query/runs/{run_id}/download.csv", headers=RILEY)).text)
    got = await client.get(f"{BASE}/query/runs/{run_id}/download.json", headers=RILEY)
    assert got.headers["content-disposition"] == 'attachment; filename="syn_loadable-query.json"'
    assert json_as_csv(got.json(), rows[0]) == rows and len(rows) == 4
    assert as_text((await client.get(f"{BASE}/query/runs/{run_id}/download.txt", headers=RILEY)).text) == rows
    assert kinds(db_session) == ["view", "csv", "json", "txt"]


async def test_json_values_are_typed_as_in_the_product(world, client):
    first = (await client.get(f"{URL}/download.json", headers=RILEY)).json()[0]
    values = list(first.values())
    assert values[0] == "syn-0001" and values[1] == "2026-11-02" and values[2] == 200000  # string, date, integer


def test_the_json_writer_types_every_data_type_and_keeps_a_decimals_digits():
    out = io.StringIO()
    json_writer(out)(["S", "I", "D", "B", "Dt", "Ts", "N"], ["string", "integer", "decimal", "boolean", "date", "datetime", "decimal"],
                     iter([["a\"b", "7", "12345678901234567890.10", True, "2026-11-02", "2026-11-02T08:00:00+00:00", None],
                           ["x", 8, Decimal("0.5"), "false", None, None, "bad"]]))
    body = out.getvalue()
    assert "12345678901234567890.10" in body  # the exact digits, never a float
    parsed = json.loads(body, parse_float=Decimal)
    assert parsed == [
        {"S": 'a"b', "I": 7, "D": Decimal("12345678901234567890.10"), "B": True, "Dt": "2026-11-02",
         "Ts": "2026-11-02T08:00:00+00:00", "N": None},
        {"S": "x", "I": 8, "D": Decimal("0.5"), "B": False, "Dt": None, "Ts": None, "N": "bad"}]


def test_a_tab_newline_return_or_backslash_inside_a_value_is_escaped_in_text():
    out = io.StringIO()
    text_writer(out)(["Name\tx", "Note"], ["string", "string"], iter([["a\tb", "line1\nline2\r\\end"], [None, "é"]]))
    body = out.getvalue()
    assert body == "Name\\tx\tNote\na\\tb\tline1\\nline2\\r\\\\end\n\té\n"
    assert as_text(body) == [["Name\tx", "Note"], ["a\tb", "line1\nline2\r\\end"], ["", "é"]]


async def test_json_and_text_are_refused_without_access_and_record_nothing(restricted, client, db_session):
    for tail in ("download.json", "download.txt"):
        refused = await client.get(f"{BASE}/products/syn_restricted/{tail}", headers=RILEY)
        assert refused.status_code == 403 and refused.json()["detail"]["outcome"] == "not_entitled", tail
    assert kinds(db_session) == []


async def test_a_run_download_is_refused_once_access_is_revoked(restricted, client, db_session):
    from core.repositories.grants import ProductGrantRepository
    from core.repositories.products import ProductRepository

    product = ProductRepository(db_session).get_by_code("syn_restricted")
    grants = ProductGrantRepository(db_session)
    grants.record(product_id=product.id, subject_type="user", subject="dev-requester", action="grant", decided_by="dev-operator")
    db_session.commit()
    spec = {"columns": ["instrument_id"], "filters": [], "sort": []}
    run_id = (await client.post(f"{BASE}/products/syn_restricted/query/runs", headers=RILEY, json={"spec": spec})).json()["run_id"]
    grants.record(product_id=product.id, subject_type="user", subject="dev-requester", action="revoke", decided_by="dev-operator")
    db_session.commit()
    for tail in ("download.json", "download.txt"):
        refused = await client.get(f"{BASE}/query/runs/{run_id}/{tail}", headers=RILEY)
        assert refused.status_code == 403 and refused.json()["detail"]["outcome"] == "not_entitled", tail
    assert kinds(db_session) == ["view"]


async def test_json_and_text_over_the_limit_are_too_many_rows_and_record_nothing(world, migrated_engine, db_session):
    world.session.commit()
    async with running_app(engine=migrated_engine, settings=Settings(_env_file=None, query_max_rows=100), session=world.session) as small:
        run_id = (await small.post(f"{URL}/query/runs", headers=RILEY,
                                   json={"spec": {**BIG, "filters": []}})).json()["run_id"]
        for path in (f"{URL}/download.json", f"{URL}/download.txt", f"{BASE}/query/runs/{run_id}/download.json",
                     f"{BASE}/query/runs/{run_id}/download.txt"):
            refused = await small.get(path, headers=RILEY)
            assert refused.status_code == 413, path
            assert refused.json()["detail"] == {"outcome": "too_many_rows", "matches": 150, "limit": 100}
    assert kinds(db_session) == ["view"]


async def test_each_json_or_text_download_is_one_audit_row(world, client, db_session):
    await client.get(f"{URL}/download.json", headers=RILEY)
    await client.get(f"{URL}/download.txt", headers=RILEY)
    month = db_session.execute(text("SELECT to_char(min(created_at) AT TIME ZONE 'UTC', 'YYYY-MM') FROM query_runs")).scalar_one()
    rows = [r for r in audit_rows(db_session, month=month) if r.kind == "query"]
    assert [(r.who, r.decision) for r in rows] == [("dev-requester", "downloaded")] * 2
    assert "as json" in rows[0].summary and "as txt" in rows[1].summary
