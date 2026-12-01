"""Where a consumer's query runs (phase 7.27, T3; plan docs/plans/phase-7.27.md, assumption 1): in the application's PostgreSQL, in a
read-only savepoint with a statement timeout, and never anywhere that can write. The savepoint is always rolled back, so the
caller's transaction is exactly as it was: it can still write the run's own row afterwards."""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from core.domain.query import Filter, QueryColumn, QuerySpec
from core.engine.query_compile import compile_query
from core.steps.query_run import QueryTimedOut, execute_compiled, read_only

LOAD = uuid.uuid4()
COLUMNS = [QueryColumn(key="t", label="Text", data_type="string")]


@pytest.fixture
def table(db_session):
    db_session.execute(text('CREATE TEMP TABLE standard_records (load_id uuid, row_number int, "values" jsonb)'))
    return db_session


def fill(session, rows: int) -> None:
    session.execute(text("INSERT INTO standard_records SELECT CAST(:l AS uuid), g, jsonb_build_object('t', repeat('x', 200) || g) "
                         "FROM generate_series(1, :n) g"), {"l": str(LOAD), "n": rows})


def contains(word: str) -> object:
    spec = QuerySpec(columns=["t"], sort=[], filters=[Filter(column="t", op="contains", value=word, value2=None, values=[])])
    compiled = compile_query(spec, COLUMNS, load_id=LOAD)
    assert not hasattr(compiled, "outcome"), compiled
    return compiled


def test_a_query_reads_its_rows_and_its_count(table):
    fill(table, 30)
    rows, count = execute_compiled(table, contains("xx"), limit=10, offset=5, timeout_ms=5000)
    assert count == 30 and len(rows) == 10 and rows[0][0].endswith("6")


def test_a_write_inside_the_read_only_section_is_refused_and_the_session_can_write_again_after_it(table):
    note = "INSERT INTO notifications (recipient, subject, body) VALUES ('dev-requester', 'probe', 'probe')"
    with pytest.raises(DBAPIError, match="read-only"):  # (a temporary table may be written in a read-only transaction: a real one may not)
        with read_only(table, timeout_ms=5000):
            table.execute(text(note))
    table.execute(text(note))
    assert table.execute(text("SELECT count(*) FROM notifications WHERE subject = 'probe'")).scalar_one() == 1


def test_a_query_over_the_time_limit_is_stopped_and_the_session_is_usable_after(table):
    fill(table, 60000)
    with pytest.raises(QueryTimedOut):
        execute_compiled(table, contains("zzz"), limit=10, offset=0, timeout_ms=1)
    table.execute(text("INSERT INTO standard_records VALUES (CAST(:l AS uuid), 0, CAST(:v AS jsonb))"),
                  {"l": str(LOAD), "v": json.dumps({"t": "ok"})})  # the transaction is not aborted
    rows, count = execute_compiled(table, contains("ok"), limit=10, offset=0, timeout_ms=20000)
    assert count == 1 and rows[0][0] == "ok"
