"""Phase 7.27, T1: QuerySpec and its compiler (core/engine/query_compile.py; plan docs/plans/phase-7.27.md, sections 3 and 4).

The compiler is pure: it validates a spec against the product's columns and compiles it to parameterised, read-only SQL.
Its meaning is proved on real PostgreSQL: a temporary table named like standard_records (it shadows the real one for this
transaction, and is rolled back with it) holds a small released load, and the compiled SQL runs on it.
"""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import text

from core.domain.query import Filter, QueryColumn, QuerySpec, SortKey
from core.engine.query_compile import MAX_FILTERS, MAX_IN_VALUES, MAX_SORT, Compiled, compile_query
from ports.config import Settings

LOAD = uuid.uuid4()
OTHER_LOAD = uuid.uuid4()

COLUMNS = [
    QueryColumn(key="ticker", label="Ticker", data_type="string"),
    QueryColumn(key="name", label="Name", data_type="string"),
    QueryColumn(key="sector", label="Sector", data_type="string"),
    QueryColumn(key="pe", label="P/E ratio", data_type="decimal"),
    QueryColumn(key="shares", label="Shares", data_type="integer"),
    QueryColumn(key="listed", label="Listed on", data_type="date"),
    QueryColumn(key="updated", label="Updated at", data_type="datetime"),
    QueryColumn(key="active", label="Active", data_type="boolean"),
]
KEYS = [c.key for c in COLUMNS]

# decimals and dates are text in the store, as the engine writes them; a missing value is JSON null or absent
ROWS = [
    (1, {"ticker": "AAA", "name": "Alpha Corp", "sector": "Technology", "pe": "25.5", "shares": 100,
         "listed": "2020-01-15", "updated": "2026-01-01T10:00:00", "active": True}),
    (2, {"ticker": "BBB", "name": "Beta Ltd", "sector": "Technology", "pe": "18.0", "shares": 200,
         "listed": "2021-06-30", "updated": "2026-02-01T00:00:00", "active": False}),
    (3, {"ticker": "CCC", "name": "Gamma", "sector": "Financials", "pe": "20", "shares": 300,
         "listed": "2019-03-01", "updated": "2026-03-01T12:30:00", "active": True}),
    (4, {"ticker": "DDD", "name": "Delta_%", "sector": "Technology", "pe": None, "shares": 400,
         "listed": "2022-01-01", "updated": "2026-01-15T00:00:00", "active": True}),
    (5, {"ticker": "EEE", "name": "epsilon", "sector": "Energy", "pe": "35.25", "shares": None,
         "listed": "2018-05-05", "updated": "2025-12-31T23:59:59", "active": False}),
    (6, {"ticker": "FFF", "name": "Zeta", "sector": "financials", "pe": "9.5", "shares": 500,
         "listed": "2023-07-07", "updated": None, "active": None}),
]


@pytest.fixture
def released(db_session):
    """One released load of six rows, and one row of another load the queries must never return."""
    db_session.execute(text('CREATE TEMP TABLE standard_records (load_id uuid, row_number int, "values" jsonb)'))
    for number, values in ROWS:
        db_session.execute(text('INSERT INTO standard_records VALUES (:l, :n, CAST(:v AS jsonb))'),
                           {"l": LOAD, "n": number, "v": json.dumps(values)})
    db_session.execute(text('INSERT INTO standard_records VALUES (:l, 99, CAST(:v AS jsonb))'),
                       {"l": OTHER_LOAD, "v": '{"ticker": "ZZZ", "sector": "Technology", "pe": "99"}'})
    return db_session


def spec(*filters: Filter, columns=("ticker",), sort=()) -> QuerySpec:
    return QuerySpec(columns=list(columns), filters=list(filters), sort=list(sort))


def f(column: str, op: str, value: str | None = None, value2: str | None = None, values=()) -> Filter:
    return Filter(column=column, op=op, value=value, value2=value2, values=list(values))


def compiled(query: QuerySpec) -> Compiled:
    result = compile_query(query, COLUMNS, load_id=LOAD)
    assert isinstance(result, Compiled), result
    return result


def run(session, query: QuerySpec, limit: int = 100, offset: int = 0):
    c = compiled(query)
    rows = session.execute(text(c.select_sql), {**c.params, "limit": limit, "offset": offset}).all()
    count = session.execute(text(c.count_sql), c.params).scalar_one()
    return rows, count


def numbers(session, *filters: Filter) -> list[int]:
    """The row numbers a filter keeps, in the file's order (the ticker AAA..FFF is the row number 1..6)."""
    rows, count = run(session, spec(*filters))
    assert count == len(rows)
    return [ord(r[0][0]) - ord("A") + 1 for r in rows]


# ---------------------------------------------------------------- what each operator means, on real PostgreSQL

CASES = [
    # text: case-insensitive, never LIKE
    (f("sector", "=", "technology"), [1, 2, 4]),
    (f("sector", "!=", "TECHNOLOGY"), [3, 5, 6]),
    (f("sector", "in", values=["TECHNOLOGY", "energy"]), [1, 2, 4, 5]),
    (f("ticker", "contains", "b"), [2]),
    (f("name", "contains", "%"), [4]),       # a percent sign is a character, not a wildcard
    (f("name", "contains", "_"), [4]),       # so is an underscore
    (f("name", "contains", "x"), []),
    (f("name", "starts_with", "ALPHA"), [1]),
    (f("name", "starts_with", "lpha"), []),
    # decimal: a missing value never matches a comparison
    (f("pe", ">", "20"), [1, 5]),
    (f("pe", ">=", "20"), [1, 3, 5]),
    (f("pe", "<", "20"), [2, 6]),
    (f("pe", "<=", "18"), [2, 6]),
    (f("pe", "=", "20"), [3]),
    (f("pe", "!=", "20"), [1, 2, 5, 6]),
    (f("pe", "between", "18", "25.5"), [1, 2, 3]),
    (f("pe", "in", values=["20", "9.5"]), [3, 6]),
    (f("pe", "is_null"), [4]),
    (f("pe", "not_null"), [1, 2, 3, 5, 6]),
    # integer
    (f("shares", ">", "250"), [3, 4, 6]),
    (f("shares", "between", "200", "300"), [2, 3]),
    (f("shares", "in", values=["100", "500"]), [1, 6]),
    (f("shares", "is_null"), [5]),
    # date
    (f("listed", ">=", "2020-01-15"), [1, 2, 4, 6]),
    (f("listed", "between", "2019-01-01", "2020-12-31"), [1, 3]),
    (f("listed", "=", "2022-01-01"), [4]),
    # datetime: a date alone is that day at 00:00
    (f("updated", ">", "2026-01-15"), [2, 3]),
    (f("updated", ">=", "2026-01-15"), [2, 3, 4]),
    (f("updated", "between", "2026-01-01T10:00:00", "2026-02-01"), [1, 2, 4]),
    # boolean
    (f("active", "=", "TRUE"), [1, 3, 4]),
    (f("active", "!=", "true"), [2, 5]),
    (f("active", "is_null"), [6]),
]


@pytest.mark.parametrize("flt, expected", CASES, ids=[f"{c[0].column} {c[0].op} {c[0].value or c[0].values}" for c in CASES])
def test_operator_keeps_the_rows_it_means_on_real_postgres(released, flt, expected):
    assert numbers(released, flt) == expected


def test_filters_are_anded(released):
    assert numbers(released, f("sector", "=", "technology"), f("pe", ">", "20")) == [1]


def test_only_the_given_load_is_read(released):
    rows, count = run(released, spec())
    assert count == 6 and "ZZZ" not in [r[0] for r in rows]


def test_sort_puts_missing_values_last_in_both_directions(released):
    desc, _ = run(released, spec(columns=("ticker", "pe"), sort=[SortKey(column="pe", direction="desc")]))
    asc, _ = run(released, spec(columns=("ticker", "pe"), sort=[SortKey(column="pe", direction="asc")]))
    assert [r[0] for r in desc] == ["EEE", "AAA", "CCC", "BBB", "FFF", "DDD"]
    assert [r[0] for r in asc] == ["FFF", "BBB", "CCC", "AAA", "EEE", "DDD"]


def test_second_sort_key_and_the_files_row_order_break_ties(released):
    tech = f("sector", "=", "technology")
    rows, _ = run(released, spec(tech, columns=("ticker",), sort=[SortKey(column="sector", direction="asc"),
                                                                  SortKey(column="pe", direction="desc")]))
    assert [r[0] for r in rows] == ["AAA", "BBB", "DDD"]
    rows, _ = run(released, spec(tech, columns=("ticker",), sort=[SortKey(column="sector", direction="asc")]))
    assert [r[0] for r in rows] == ["AAA", "BBB", "DDD"]  # all equal: row_number decides


def test_result_columns_follow_the_products_order_whatever_the_chip_order(released):
    c = compiled(spec(columns=("pe", "ticker")))
    assert c.keys == ("ticker", "pe") and c.labels == ("Ticker", "P/E ratio") and c.data_types == ("string", "decimal")
    rows, _ = run(released, spec(columns=("pe", "ticker")))
    assert rows[0] == ("AAA", "25.5")


def test_values_keep_their_stored_json_types(released):
    rows, _ = run(released, spec(columns=("ticker", "shares", "active", "pe")))
    assert rows[0] == ("AAA", "25.5", 100, True) and rows[3][1] is None  # the product's order; JSON null is None


def test_a_page_is_a_slice_and_the_count_is_the_whole_match(released):
    rows, count = run(released, spec(), limit=2, offset=2)
    assert [r[0] for r in rows] == ["CCC", "DDD"] and count == 6


def test_the_whole_table_spec_is_every_column_and_nothing_else(released):
    whole = QuerySpec(columns=KEYS, filters=[], sort=[])
    rows, count = run(released, whole)
    assert count == 6 and len(compiled(whole).keys) == 8
    assert [r[0] for r in rows] == ["AAA", "BBB", "CCC", "DDD", "EEE", "FFF"]


# ---------------------------------------------------------------- the SQL text is code's, the values are parameters

HOSTILE = ["'; DROP TABLE standard_records; --", "%", "_", "\\", "x" * 200, "Robert'); DELETE FROM standard_records;--"]


@pytest.mark.parametrize("value", HOSTILE)
@pytest.mark.parametrize("op", ["=", "!=", "contains", "starts_with"])
def test_a_hostile_text_value_is_only_ever_a_parameter(released, op, value):
    c = compiled(spec(f("name", op, value)))
    for sql in (c.select_sql, c.count_sql):
        assert (len(value) < 3 or value not in sql) and "DROP" not in sql and "DELETE" not in sql  # "_" is in any SQL
        assert sql.lstrip().upper().startswith("SELECT") and ";" not in sql
    assert value in c.params.values()
    run(released, spec(f("name", op, value)))
    assert run(released, spec())[1] == 6  # the table is still there


def test_the_in_list_is_one_array_parameter(released):
    c = compiled(spec(f("sector", "in", values=["a", "b", "c"])))
    assert ["a", "b", "c"] in c.params.values()


def test_a_column_key_is_a_parameter_too_so_it_is_never_in_the_sql_text(released):
    c = compiled(spec(f("sector", "=", "technology"), columns=("ticker",), sort=[SortKey(column="pe", direction="asc")]))
    for key in KEYS:
        assert f'"{key}"' not in c.select_sql and f"'{key}'" not in c.select_sql
    assert {"ticker", "sector", "pe"} <= set(c.params.values())


def test_the_sql_is_the_same_text_for_the_same_shape_of_spec():
    a, b = compiled(spec(f("pe", ">", "20"))), compiled(spec(f("pe", ">", "99")))
    assert a.select_sql == b.select_sql and a.params != b.params


# ---------------------------------------------------------------- the spec hash

def test_the_hash_ignores_the_order_the_columns_were_chosen_in_and_follows_everything_else():
    a = compiled(spec(columns=("ticker", "pe")))
    b = compiled(spec(columns=("pe", "ticker")))
    c = compiled(spec(f("pe", ">", "20"), columns=("ticker", "pe")))
    d = compiled(spec(f("pe", ">", "21"), columns=("ticker", "pe")))
    assert a.spec_hash == b.spec_hash and len(a.spec_hash) == 64
    assert len({a.spec_hash, c.spec_hash, d.spec_hash}) == 3
    assert b.spec.columns == ["ticker", "pe"]


# ---------------------------------------------------------------- typed refusals

def refused(query: QuerySpec):
    result = compile_query(query, COLUMNS, load_id=LOAD)
    assert not isinstance(result, Compiled), "expected a refusal"
    return result


def test_unknown_column_names_where_it_was_used():
    r = refused(spec(columns=("ticker", "nope")))
    assert (r.outcome, r.column, r.where, r.index) == ("unknown_column", "nope", "columns", 1)
    r = refused(spec(f("sector", "=", "x"), f('x"; DROP', "=", "x")))
    assert (r.outcome, r.where, r.index) == ("unknown_column", "filter", 1)
    r = refused(spec(sort=[SortKey(column="nope", direction="asc")]))
    assert (r.outcome, r.where, r.index) == ("unknown_column", "sort", 0)


@pytest.mark.parametrize("column, op", [
    ("sector", ">"), ("sector", "between"), ("pe", "contains"), ("pe", "starts_with"), ("shares", "contains"),
    ("listed", "starts_with"), ("active", "<"), ("active", "in"), ("active", "contains"), ("updated", "contains"),
])
def test_an_operator_the_type_does_not_allow_is_refused_with_what_it_does_allow(column, op):
    r = refused(spec(f(column, op, "1", "2", ["1"])))
    assert r.outcome == "bad_operator_for_type" and (r.column, r.op, r.index) == (column, op, 0)
    assert op not in r.allowed and r.allowed and r.data_type


@pytest.mark.parametrize("column, op, value, value2, values", [
    ("shares", "=", "20.5", None, ()), ("shares", "=", "abc", None, ()), ("shares", ">", "", None, ()),
    ("pe", "=", "NaN", None, ()), ("pe", "=", "Infinity", None, ()), ("pe", "=", "twenty", None, ()),
    ("pe", "between", "1", "x", ()), ("pe", "in", None, None, ["1", "x"]),
    ("listed", "=", "2026-13-01", None, ()), ("listed", "=", "01/02/2026", None, ()), ("listed", "=", "yesterday", None, ()),
    ("updated", ">", "soon", None, ()), ("active", "=", "yes", None, ()), ("active", "=", "1", None, ()),
    ("sector", "=", "   ", None, ()), ("sector", "=", "x" * 201, None, ()), ("sector", "contains", "", None, ()),
    ("sector", "in", None, None, ["a", ""]),
    ("sector", "=", None, None, ()), ("pe", "between", "1", None, ()),  # a required value is missing
])
def test_a_value_that_does_not_cast_to_the_columns_type_is_bad_value(column, op, value, value2, values):
    r = refused(spec(f(column, op, value, value2, values)))
    assert r.outcome == "bad_value" and r.column == column and r.index == 0 and r.reason


@pytest.mark.parametrize("query", [
    QuerySpec(columns=[], filters=[], sort=[]),
    spec(columns=("ticker", "ticker")),
    spec(*[f("pe", ">", str(i)) for i in range(MAX_FILTERS + 1)]),
    spec(sort=[SortKey(column=k, direction="asc") for k in KEYS[: MAX_SORT + 1]]),
    spec(sort=[SortKey(column="pe", direction="asc"), SortKey(column="pe", direction="desc")]),
    spec(f("pe", "between", "30", "20")),                       # out of order
    spec(f("listed", "between", "2026-02-01", "2026-01-01")),
    spec(f("pe", "in", values=[])),
    spec(f("shares", "in", values=[str(i) for i in range(MAX_IN_VALUES + 1)])),
    spec(f("pe", "is_null", "1")),                              # a value on a test that takes none
    spec(f("pe", "not_null", values=["1"])),
    spec(f("pe", "=", "1", "2")),                               # a second value on a one-value operator
    spec(f("pe", "=", "1", values=["1"])),
    spec(f("pe", "in", "1", values=["1"])),
])
def test_a_spec_that_breaks_a_limit_or_a_shape_rule_is_bad_spec(query):
    r = refused(query)
    assert r.outcome == "bad_spec" and r.reason


def test_the_limits_themselves_are_accepted():
    assert isinstance(compile_query(spec(*[f("pe", ">", str(i)) for i in range(MAX_FILTERS)]), COLUMNS, load_id=LOAD), Compiled)
    assert isinstance(compile_query(spec(f("shares", "in", values=[str(i) for i in range(MAX_IN_VALUES)])), COLUMNS,
                                    load_id=LOAD), Compiled)
    assert isinstance(compile_query(spec(f("sector", "=", "x" * 200)), COLUMNS, load_id=LOAD), Compiled)


def test_a_filter_may_use_a_column_that_is_not_selected(released):
    assert numbers(released, f("shares", ">", "450")) == [6]


def test_limits_come_from_settings_with_the_defaults_of_the_plan():
    s = Settings(_env_file=None)
    assert (s.query_timeout_seconds, s.query_max_rows, s.query_page_max) == (20, 200000, 200)
