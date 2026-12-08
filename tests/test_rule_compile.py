"""Phase 7.38, T1: the rule spec and its compiler (core/domain/rule_spec.py, core/engine/rule_compile.py; plan
docs/plans/phase-7.38.md, section 4).

The compiler is pure: a RuleSpec (the condition a GOOD row meets) and the feed's mapped elements give exactly one plain SELECT
of `_row` FROM curated, or a typed refusal. Its meaning is proved in the real sandbox: a small curated table, the compiled SQL
run by Sandbox.run_rule() after lock(), and the flagged rows compared.
"""

from __future__ import annotations

import pytest

from core.domain.rule_spec import Condition, RuleColumn, RuleSpec
from core.domain.rules import RuleReference
from core.engine.references import ReferenceTable
from core.engine.rule_compile import (MAX_CONDITIONS, MAX_IN_VALUES, MAX_ROW_KEY_COLUMNS, CompiledRule, compile_rule)
from core.engine.sandbox import Sandbox, check_rule_sql

COLUMNS = [
    RuleColumn(key="ticker", data_type="string"),
    RuleColumn(key="currency", data_type="string"),
    RuleColumn(key="isin", data_type="string"),
    RuleColumn(key="close_price", data_type="decimal"),
    RuleColumn(key="high_price", data_type="decimal"),
    RuleColumn(key="low_price", data_type="decimal"),
    RuleColumn(key="volume", data_type="integer"),
    RuleColumn(key="lot_size", data_type="integer"),
    RuleColumn(key="price_date", data_type="date"),
    RuleColumn(key="updated", data_type="datetime"),
    RuleColumn(key="active", data_type="boolean"),
]
BONDS = RuleReference(feed_code="syn_bond_reference", element_key="isin")
ALLOWED = [BONDS]

# _row, ticker, currency, isin, close, high, low, volume, lot, date, updated, active. Row 4 is empty everywhere.
CURATED = """
CREATE TABLE curated AS SELECT * FROM (VALUES
 (1, 'AAA', 'USD', 'US0000000001', 100.5, 110, 90, 1000, 100, DATE '2024-01-02', TIMESTAMP '2024-01-02 10:00:00', true),
 (2, 'BBB', 'usd', 'US0000000001', -1, 50, 60, -5, 250, DATE '2024-01-02', TIMESTAMP '2024-01-03 00:00:00', false),
 (3, 'CCC', 'EUR', 'US0000000003', 20000, 10, 10, 0, 300, DATE '2024-01-03', NULL, true),
 (4, NULL, NULL, NULL, NULL, NULL, 5, NULL, NULL, NULL, NULL, NULL),
 (5, 'O''NEIL', 'GBP', 'US0000000005', 0, 1, 1, 7, 0, DATE '2024-01-04', TIMESTAMP '2024-01-04 12:00:00', false),
 (6, 'AAB', 'JPY', 'US0000000001', 10000, 2, 1, 100, 50, DATE '2024-01-02', TIMESTAMP '2024-01-05 00:00:00', true)
) t(_row, ticker, currency, isin, close_price, high_price, low_price, volume, lot_size, price_date, updated, active)
"""
CASTS = ("CREATE TABLE typed AS SELECT _row::BIGINT AS _row, ticker::VARCHAR AS ticker, currency::VARCHAR AS currency, "
         "isin::VARCHAR AS isin, close_price::DECIMAL(38,10) AS close_price, high_price::DECIMAL(38,10) AS high_price, "
         "low_price::DECIMAL(38,10) AS low_price, volume::BIGINT AS volume, lot_size::BIGINT AS lot_size, "
         "price_date::DATE AS price_date, updated::TIMESTAMP AS updated, active::BOOLEAN AS active FROM curated")
NOT_EMPTY = {1, 2, 3, 5, 6}


def cond(kind="value", column=None, op=None, value=None, value2=None, values=(), other_column=None, columns=(),
         feed_code=None, element_key=None) -> Condition:
    return Condition(kind=kind, column=column, op=op, value=value, value2=value2, values=list(values),
                     other_column=other_column, columns=list(columns), feed_code=feed_code, element_key=element_key)


def spec(*conditions: Condition, combine="all") -> RuleSpec:
    return RuleSpec(combine=combine, conditions=list(conditions))


def compiled(rule: RuleSpec) -> CompiledRule:
    result = compile_rule(rule, COLUMNS, ALLOWED)
    assert isinstance(result, CompiledRule), result
    return result


def flagged(rule: RuleSpec, reference_values=("US0000000001", "US0000000003")) -> set[int]:
    """The rows the compiled SQL flags, run as the engine runs a rule: in the locked sandbox."""
    result = compiled(rule)
    box = Sandbox(timeout_seconds=10)
    try:
        box.execute(CURATED)
        box.execute(CASTS)
        box.execute("DROP TABLE curated")
        box.execute("ALTER TABLE typed RENAME TO curated")
        for ref in result.references:
            box.load_reference(ReferenceTable(table=ref.table, feed_code=ref.feed_code, element_key=ref.element_key,
                                              data_type="string", values=list(reference_values)))
        box.lock()
        rows = set(box.run_rule(result.sql, [r.table for r in result.references]))
        assert box.run_rule("SELECT _row FROM curated WHERE _row = 1") == [1]  # the table is still there
        return rows
    finally:
        box.close()


# ---------------------------------------------------------------- every operator per type

OPERATORS = [
    # string
    ("ticker", "=", "AAA", None, (), {2, 3, 5, 6}),
    ("ticker", "!=", "AAA", None, (), {1}),
    ("ticker", "in", None, None, ("AAA", "BBB"), {3, 5, 6}),
    ("ticker", "contains", "A", None, (), {2, 3, 5}),
    ("ticker", "starts_with", "AA", None, (), {2, 3, 5}),
    ("ticker", "is_null", None, None, (), NOT_EMPTY),
    ("ticker", "not_null", None, None, (), {4}),
    # integer
    ("volume", "=", "7", None, (), {1, 2, 3, 6}),
    ("volume", "!=", "7", None, (), {5}),
    ("volume", "<", "100", None, (), {1, 6}),
    ("volume", "<=", "100", None, (), {1}),
    ("volume", ">", "0", None, (), {2, 3}),
    ("volume", ">=", "0", None, (), {2}),
    ("volume", "between", "0", "100", (), {1, 2}),
    ("volume", "in", None, None, ("0", "7"), {1, 2, 6}),
    ("volume", "is_null", None, None, (), NOT_EMPTY),
    ("volume", "not_null", None, None, (), {4}),
    ("volume", "multiple_of", "10", None, (), {2, 5}),
    # decimal
    ("close_price", "=", "0", None, (), {1, 2, 3, 6}),
    ("close_price", "!=", "0", None, (), {5}),
    ("close_price", "<", "10000", None, (), {3, 6}),
    ("close_price", "<=", "10000", None, (), {3}),
    ("close_price", ">", "0", None, (), {2, 5}),
    ("close_price", ">=", "0", None, (), {2}),
    ("close_price", "between", "0", "10000", (), {2, 3}),
    ("close_price", "in", None, None, ("0", "100.5"), {2, 3, 6}),
    ("close_price", "is_null", None, None, (), NOT_EMPTY),
    ("close_price", "not_null", None, None, (), {4}),
    ("close_price", "multiple_of", "1000", None, (), {1, 2}),
    ("close_price", "multiple_of", "0.5", None, (), set()),
    # date
    ("price_date", "=", "2024-01-02", None, (), {3, 5}),
    ("price_date", "!=", "2024-01-02", None, (), {1, 2, 6}),
    ("price_date", "<", "2024-01-03", None, (), {3, 5}),
    ("price_date", "<=", "2024-01-03", None, (), {5}),
    ("price_date", ">", "2024-01-02", None, (), {1, 2, 6}),
    ("price_date", ">=", "2024-01-03", None, (), {1, 2, 6}),
    ("price_date", "between", "2024-01-03", "2024-01-04", (), {1, 2, 6}),
    ("price_date", "in", None, None, ("2024-01-03", "2024-01-04"), {1, 2, 6}),
    ("price_date", "not_null", None, None, (), {4}),
    ("price_date", "is_null", None, None, (), NOT_EMPTY),
    # datetime (row 3 has no value either)
    ("updated", "=", "2024-01-03T00:00:00", None, (), {1, 5, 6}),
    ("updated", "!=", "2024-01-03T00:00:00", None, (), {2}),
    ("updated", "<", "2024-01-04", None, (), {5, 6}),
    ("updated", "<=", "2024-01-04T12:00:00", None, (), {6}),
    ("updated", ">", "2024-01-03", None, (), {1, 2}),
    ("updated", ">=", "2024-01-03", None, (), {1}),
    ("updated", "between", "2024-01-03", "2024-01-04T12:00:00", (), {1, 6}),
    ("updated", "in", None, None, ("2024-01-02T10:00:00", "2024-01-05"), {2, 5}),
    ("updated", "is_null", None, None, (), {1, 2, 5, 6}),
    ("updated", "not_null", None, None, (), {3, 4}),
    # boolean
    ("active", "=", "true", None, (), {2, 5}),
    ("active", "!=", "true", None, (), {1, 3, 6}),
    ("active", "is_null", None, None, (), NOT_EMPTY),
    ("active", "not_null", None, None, (), {4}),
]


@pytest.mark.parametrize("column, op, value, value2, values, expected", OPERATORS)
def test_each_operator_per_type_flags_the_rows_that_break_it(column, op, value, value2, values, expected):
    rule = spec(cond(column=column, op=op, value=value, value2=value2, values=values))
    assert flagged(rule) == expected


def test_the_sql_is_one_plain_select_of_row_from_curated_with_quoted_identifiers_and_literals():
    result = compiled(spec(cond(column="close_price", op="between", value="0", value2="10000")))
    assert result.sql == ('SELECT _row FROM curated WHERE ("close_price" IS NOT NULL AND "close_price" NOT BETWEEN '
                          "CAST('0' AS DECIMAL(38,10)) AND CAST('10000' AS DECIMAL(38,10)))")
    check_rule_sql(result.sql)
    assert result.element_keys == ["close_price"] and result.references == []


def test_a_text_value_is_an_escaped_literal_and_matches_exactly():
    result = compiled(spec(cond(column="ticker", op="=", value="O'NEIL")))
    assert "'O''NEIL'" in result.sql
    assert flagged(spec(cond(column="ticker", op="=", value="O'NEIL"))) == {1, 2, 3, 6}


def test_text_operators_are_exact_so_lower_case_usd_breaks_a_list_of_upper_case_codes():
    assert flagged(spec(cond(column="currency", op="in", values=("USD", "EUR", "GBP")))) == {2, 6}


# ---------------------------------------------------------------- the other kinds


def test_column_comparison_flags_rows_where_high_is_below_low():
    rule = spec(cond(kind="compare", column="high_price", op=">=", other_column="low_price"))
    assert flagged(rule) == {2}  # row 4 has no high price: it passes
    assert compiled(rule).element_keys == ["high_price", "low_price"]


@pytest.mark.parametrize("op, expected", [("=", {1, 2, 6}), ("!=", {3, 5}), ("<", {1, 3, 5, 6}), ("<=", {1, 6}),
                                          (">", {2, 3, 5}), (">=", {2})])
def test_every_comparison_between_two_columns(op, expected):
    assert flagged(spec(cond(kind="compare", column="high_price", op=op, other_column="low_price"))) == expected


def test_one_row_per_flags_every_row_of_a_repeated_key_and_never_one_with_an_empty_key_column():
    rule = spec(cond(kind="one_row_per", columns=("isin", "price_date")))
    assert flagged(rule) == {1, 2, 6}
    assert compiled(rule).element_keys == ["isin", "price_date"]


def test_exists_in_declares_its_reference_and_reads_that_table():
    rule = spec(cond(kind="exists_in", column="isin", feed_code="syn_bond_reference", element_key="isin"))
    result = compiled(rule)
    assert result.references == [BONDS]
    assert '"ref_syn_bond_reference_isin"' in result.sql
    check_rule_sql(result.sql, [BONDS.table])
    assert flagged(rule) == {5}  # row 4 has no ISIN: it passes


def test_all_flags_a_row_that_breaks_any_condition_and_any_a_row_that_breaks_every_condition():
    both = (cond(column="ticker", op="=", value="AAA"), cond(column="ticker", op="=", value="BBB"))
    assert flagged(spec(*both, combine="any")) == {3, 5, 6}
    assert flagged(spec(*both, combine="all")) == NOT_EMPTY
    assert flagged(spec(cond(column="close_price", op=">=", value="0"), cond(column="volume", op=">=", value="0"))) == {2}


# ---------------------------------------------------------------- the null policy


def test_an_empty_value_passes_every_condition_except_must_be_present_and_must_be_empty():
    present = cond(column="ticker", op="not_null")
    empty = cond(column="ticker", op="is_null")
    for c in (cond(column="ticker", op="=", value="AAA"), cond(column="volume", op="multiple_of", value="10"),
              cond(column="close_price", op="between", value="0", value2="1"),
              cond(kind="compare", column="high_price", op="=", other_column="low_price"),
              cond(kind="one_row_per", columns=("isin",)),
              cond(kind="exists_in", column="isin", feed_code="syn_bond_reference", element_key="isin")):
        assert 4 not in flagged(spec(c)), c
    assert 4 in flagged(spec(present)) and 4 not in flagged(spec(empty))
    assert flagged(spec(cond(column="close_price", op=">=", value="0"), present)) == {2, 4}
    assert "must be present" in RuleSpec.__doc__ and "passes every condition" in RuleSpec.__doc__


# ---------------------------------------------------------------- injection attempts


@pytest.mark.parametrize("value", ["x'; DROP TABLE curated; --", "a' OR '1'='1", "/* c */ AAA", "AAA -- c", "AAA; SELECT 1",
                                   "Ünïcode ✓ 名前", "'", "''", "\\'"])
def test_a_value_that_looks_like_sql_is_an_escaped_literal_in_one_statement_the_sandbox_accepts(value):
    rule = spec(cond(column="ticker", op="=", value=value))
    sql = compiled(rule).sql
    check_rule_sql(sql)  # exactly one plain SELECT
    assert flagged(rule) == NOT_EMPTY  # no ticker equals the value, and curated is still there (flagged() checks)
    assert flagged(spec(cond(column="ticker", op="in", values=(value, "AAA")))) == {2, 3, 5, 6}


@pytest.mark.parametrize("value", ["AAA\x00", "A\nB", "A\rB", "A\tB", "\x7f"])
def test_a_text_value_with_a_control_character_is_refused(value):
    result = compile_rule(spec(cond(column="ticker", op="=", value=value)), COLUMNS, ALLOWED)
    assert result.outcome == "bad_value" and result.column == "ticker" and result.index == 0


@pytest.mark.parametrize("value", ["1; DROP TABLE curated", "1 OR 1=1", "0x10", "1e3", "１"])
def test_a_number_that_is_not_plain_digits_is_refused(value):
    result = compile_rule(spec(cond(column="volume", op="=", value=value)), COLUMNS, ALLOWED)
    assert result.outcome == "bad_value"


def test_a_column_name_never_reaches_the_sql_unless_it_is_a_mapped_element():
    result = compile_rule(spec(cond(column='ticker" IS NULL OR "1', op="not_null")), COLUMNS, ALLOWED)
    assert result.outcome == "unknown_column"


# ---------------------------------------------------------------- every refusal


def refusal(*conditions, combine="all", allowed=ALLOWED):
    result = compile_rule(spec(*conditions, combine=combine), COLUMNS, allowed)
    assert not isinstance(result, CompiledRule), result
    return result


def test_unknown_column_in_each_kind():
    assert refusal(cond(column="nope", op="not_null")).model_dump() == {
        "outcome": "unknown_column", "column": "nope", "index": 0}
    assert refusal(cond(column="ticker", op="not_null"),
                   cond(kind="compare", column="high_price", op=">=", other_column="nope")).index == 1
    assert refusal(cond(kind="one_row_per", columns=("isin", "nope"))).column == "nope"
    assert refusal(cond(kind="exists_in", column="nope", feed_code="syn_bond_reference",
                        element_key="isin")).outcome == "unknown_column"


@pytest.mark.parametrize("c, data_type", [
    (cond(column="volume", op="contains", value="1"), "integer"),
    (cond(column="ticker", op="multiple_of", value="2"), "string"),
    (cond(column="ticker", op="<", value="A"), "string"),
    (cond(column="active", op="between", value="true", value2="false"), "boolean"),
    (cond(column="price_date", op="multiple_of", value="2"), "date"),
    (cond(kind="compare", column="ticker", op="<", other_column="currency"), "string"),
    (cond(column="active", op=">", value="true"), "boolean"),
])
def test_bad_operator_for_type(c, data_type):
    result = refusal(c)
    assert result.outcome == "bad_operator_for_type" and result.data_type == data_type and result.op == c.op
    assert c.op not in result.allowed


@pytest.mark.parametrize("c", [
    cond(column="volume", op="=", value="abc"),
    cond(column="price_date", op="=", value="2024-13-01"),
    cond(column="updated", op="=", value="yesterday"),
    cond(column="active", op="=", value="yes"),
    cond(column="close_price", op="=", value="NaN"),
    cond(column="volume", op="multiple_of", value="0"),
    cond(column="volume", op="multiple_of", value="-5"),
    cond(column="ticker", op="=", value=""),
    cond(column="ticker", op="=", value="x" * 201),
    cond(column="volume", op="in", values=("1", "two")),
])
def test_bad_value(c):
    assert refusal(c).outcome == "bad_value"


@pytest.mark.parametrize("c, shown", [(cond(column="volume", op="between", value="1", value2="ten"), "ten"),
                                      (cond(column="volume", op="between", value="one", value2="10"), "one"),
                                      (cond(column="volume", op="in", values=("1", "two", "3")), "two")])
def test_a_bad_value_names_the_value_that_failed(c, shown):
    assert refusal(c).value == shown


def test_type_mismatch_between_two_columns():
    result = refusal(cond(kind="compare", column="ticker", op="=", other_column="volume"))
    assert result.model_dump() == {"outcome": "type_mismatch", "column": "ticker", "other_column": "volume", "index": 0,
                                   "data_type": "string", "other_type": "integer"}


@pytest.mark.parametrize("conditions", [
    (),
    tuple(cond(column="ticker", op="not_null") for _ in range(MAX_CONDITIONS + 1)),
    (cond(column="volume", op="between", value="10", value2="1"),),
    (cond(column="volume", op="between", value="1"),),
    (cond(column="volume", op="=", value=None),),
    (cond(column="volume", op="in", value="1", values=("1",)),),
    (cond(column="volume", op="in", values=tuple(str(n) for n in range(MAX_IN_VALUES + 1))),),
    (cond(column="volume", op="in"),),
    (cond(column="volume", op="not_null", value="1"),),
    (cond(column="volume", op="=", value="1", other_column="lot_size"),),
    (cond(column=None, op="not_null"),),
    (cond(column="volume", op=None),),
    (cond(kind="one_row_per"),),
    (cond(kind="one_row_per", columns=("isin", "isin")),),
    (cond(kind="one_row_per", columns=tuple(c.key for c in COLUMNS[:MAX_ROW_KEY_COLUMNS + 1])),),
    (cond(kind="one_row_per", column="isin", columns=("isin",)),),
    (cond(kind="compare", column="high_price", op="between", other_column="low_price"),),
    (cond(kind="compare", column="high_price", op=">=", other_column=None),),
    (cond(kind="compare", column="high_price", op=">=", other_column="high_price"),),
    (cond(kind="exists_in", column="isin", feed_code="syn_bond_reference", element_key=None),),
    (cond(kind="exists_in", column="isin", op="=", feed_code="syn_bond_reference", element_key="isin"),),
])
def test_bad_spec(conditions):
    assert refusal(*conditions).outcome == "bad_spec"


def test_reference_not_allowed():
    result = refusal(cond(kind="exists_in", column="isin", feed_code="syn_other", element_key="isin"))
    assert result.model_dump() == {"outcome": "reference_not_allowed", "feed_code": "syn_other", "element_key": "isin",
                                   "index": 0}
    assert refusal(cond(kind="exists_in", column="isin", feed_code="syn_bond_reference", element_key="isin"),
                   allowed=[]).outcome == "reference_not_allowed"


def test_an_exists_in_column_must_have_the_type_of_the_element_it_is_looked_up_in():
    result = refusal(cond(kind="exists_in", column="volume", feed_code="syn_bond_reference", element_key="isin"))
    assert result.outcome == "type_mismatch"


def test_the_compiler_names_each_element_once_in_order_of_first_use():
    result = compiled(spec(cond(column="volume", op=">=", value="0"),
                           cond(kind="compare", column="high_price", op=">=", other_column="low_price"),
                           cond(column="volume", op="not_null"), cond(kind="one_row_per", columns=("isin", "price_date"))))
    assert result.element_keys == ["volume", "high_price", "low_price", "isin", "price_date"]
