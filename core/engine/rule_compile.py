"""The rule compiler (phase 7.38, T1; plan docs/plans/phase-7.38.md, section 4). Pure: no session, no clock, no model.

compile_rule() checks a RuleSpec against the feed's mapped elements and the references it is offered (7.32b), and compiles it
to exactly one plain SELECT of `_row` FROM curated, the shape the sandbox runs (core/engine/sandbox.check_rule_sql). The SQL
is built only from fixed fragments chosen by the condition's kind, operator and the column's type. A column is used only when
it is a mapped element, and only through the engine's quoted(); a value only after it was checked against the column's type,
written as a literal (text through the engine's literal(): quotes doubled; numbers as plain digits; dates and times in ISO
form). Nothing else a person or a model wrote reaches the statement. Anything the spec cannot mean is a typed refusal.

Each condition becomes the predicate "this row BREAKS the condition", with the null policy written out (an empty value
passes everything but is_null and not_null). combine "all" flags a row that breaks any condition (the predicates joined with
OR); combine "any" flags a row that breaks every condition (AND).
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass

from core.domain.rule_spec import (COMPARISONS, Condition, ReferenceNotAllowed, RuleBadOperatorForType, RuleBadSpec,
                                   RuleBadValue, RuleColumn, RuleSpec, RuleSpecRefusal, RuleUnknownColumn, TypeMismatch)
from core.domain.rules import RuleReference
from core.engine.query_compile import ALLOWED_OPERATORS, MAX_IN_VALUES
from core.engine.query_compile import _cast as cast_text
from core.engine.transform import literal, quoted

MAX_CONDITIONS, MAX_ROW_KEY_COLUMNS = 10, 5
DECIMAL_DIGITS, DECIMAL_PLACES = 28, 10  # what DECIMAL(38,10), the engine's decimal (TYPE_SQL), holds

VALUE_OPERATORS: dict[str, tuple[str, ...]] = {
    t: ops + (("multiple_of",) if t in ("integer", "decimal") else ()) for t, ops in ALLOWED_OPERATORS.items()}
COMPARE_OPERATORS: dict[str, tuple[str, ...]] = {
    t: COMPARISONS if t in ("integer", "decimal", "date", "datetime") else ("=", "!=") for t in ALLOWED_OPERATORS}
# the comparison a row that BREAKS `x op v` meets
BROKEN = {"=": "<>", "!=": "=", "<": ">=", "<=": ">", ">": "<=", ">=": "<"}
_NO_VALUE = ("is_null", "not_null")
_CONTROL = {chr(n) for n in range(32)} | {"\x7f"}


@dataclass(frozen=True)
class CompiledRule:
    sql: str
    element_keys: list[str]  # every element the rule reads, in order of first use
    references: list[RuleReference]  # the ref_ tables it declares (exists_in), in order
    spec: RuleSpec


def _value_sql(data_type: str, text: str) -> str:
    """The value as a SQL literal of the column's type, or ValueError with the reason."""
    if data_type != "string" and not text.isascii():
        raise ValueError("use plain digits and letters")
    if data_type == "string" and any(ch in _CONTROL for ch in text):
        raise ValueError("a text value cannot hold a control character (a tab or a line break)")
    value = cast_text(data_type, text)
    if data_type == "string":
        return literal(value)
    if data_type == "integer":
        return str(int(value))
    if data_type == "decimal":
        digits = format(value, "f")
        whole, _, places = digits.lstrip("-").partition(".")
        if len(whole.lstrip("0")) > DECIMAL_DIGITS or len(places.rstrip("0")) > DECIMAL_PLACES:
            raise ValueError(f"at most {DECIMAL_DIGITS} digits before the point and {DECIMAL_PLACES} after it")
        return f"CAST({literal(digits)} AS DECIMAL(38,10))"
    if data_type == "date":
        return f"DATE {literal(value.isoformat())}"
    if data_type == "datetime":
        return f"TIMESTAMP {literal(value.isoformat(sep=' '))}"
    return "true" if value else "false"  # boolean


def _shape(c: Condition) -> str | None:
    """Why the fields given do not fit the condition's kind and operator, or None."""
    unused = {"value": (c.other_column, c.columns, c.feed_code, c.element_key),
              "compare": (c.value, c.value2, c.values, c.columns, c.feed_code, c.element_key),
              "one_row_per": (c.column, c.op, c.value, c.value2, c.values, c.other_column, c.feed_code, c.element_key),
              "exists_in": (c.op, c.value, c.value2, c.values, c.other_column, c.columns)}[c.kind]
    if any(v not in (None, []) for v in unused):
        return f'a "{c.kind}" condition has a field it does not use'
    if c.kind == "one_row_per":
        if not 1 <= len(c.columns) <= MAX_ROW_KEY_COLUMNS:
            return f"one row per needs 1 to {MAX_ROW_KEY_COLUMNS} columns"
        if len(set(c.columns)) != len(c.columns):
            return "one row per names a column twice"
        return None
    if not c.column:
        return f'a "{c.kind}" condition needs a column'
    if c.kind == "exists_in":
        return None if c.feed_code and c.element_key else "exists in needs a feed code and an element key"
    if c.op is None:
        return f'a "{c.kind}" condition needs an operator'
    if c.kind == "compare":
        if c.op not in COMPARISONS:
            return f'a comparison of two columns uses {", ".join(COMPARISONS)}, not "{c.op}"'
        if not c.other_column:
            return "a comparison needs the other column"
        return "a column is not compared with itself" if c.other_column == c.column else None
    if c.op in _NO_VALUE:
        return f'"{c.op}" takes no value' if (c.value is not None or c.value2 is not None or c.values) else None
    if c.op == "in":
        if c.value is not None or c.value2 is not None:
            return '"in" takes a list of values, not value or value2'
        return None if 1 <= len(c.values) <= MAX_IN_VALUES else f'"in" needs 1 to {MAX_IN_VALUES} values'
    if c.values:
        return f'"{c.op}" takes no list of values'
    if c.value is None:
        return f'"{c.op}" needs a value'
    if c.op == "between":
        return None if c.value2 is not None else '"between" needs a lower and an upper value'
    return f'"{c.op}" takes one value' if c.value2 is not None else None


def _value_condition(i: int, c: Condition, column: RuleColumn) -> str | RuleSpecRefusal:
    allowed = VALUE_OPERATORS[column.data_type]
    if c.op not in allowed:
        return RuleBadOperatorForType(column=column.key, data_type=column.data_type, op=c.op, index=i, allowed=list(allowed))
    x = quoted(column.key)
    if c.op == "not_null":
        return f"{x} IS NULL"
    if c.op == "is_null":
        return f"{x} IS NOT NULL"
    checking: list[str | None] = [None]  # the value being checked, named in a refusal

    def lit(text: str) -> str:
        checking[0] = text
        return _value_sql(column.data_type, text)

    try:
        if c.op == "in":
            listed = ", ".join(lit(t) for t in c.values)
            return f"{x} IS NOT NULL AND {x} NOT IN ({listed})"
        v = lit(c.value)
        if c.op == "between":
            w = lit(c.value2)
            if cast_text(column.data_type, c.value) > cast_text(column.data_type, c.value2):
                return RuleBadSpec(reason=f'condition {i + 1}: "between" needs the lower value first')
            return f"{x} IS NOT NULL AND {x} NOT BETWEEN {v} AND {w}"
        if c.op == "multiple_of":
            if cast_text(column.data_type, c.value) <= 0:
                raise ValueError("a multiple of needs a number above 0")
            return f"{x} IS NOT NULL AND {x} % {v} <> 0"
        if c.op == "contains":
            return f"{x} IS NOT NULL AND NOT contains({x}, {v})"
        if c.op == "starts_with":
            return f"{x} IS NOT NULL AND NOT starts_with({x}, {v})"
        return f"{x} IS NOT NULL AND {x} {BROKEN[c.op]} {v}"
    except ValueError as exc:
        return RuleBadValue(column=column.key, index=i, value=checking[0], reason=str(exc))


def _condition(i: int, c: Condition, by_key: dict[str, RuleColumn], allowed_references: Collection[RuleReference],
               used: list[str], references: list[RuleReference]) -> str | RuleSpecRefusal:
    problem = _shape(c)
    if problem:
        return RuleBadSpec(reason=f"condition {i + 1}: {problem}")
    named = c.columns if c.kind == "one_row_per" else [c.column] + ([c.other_column] if c.kind == "compare" else [])
    for key in named:
        if key not in by_key:
            return RuleUnknownColumn(column=key, index=i)
    used.extend(k for k in named if k not in used)
    if c.kind == "one_row_per":
        keys = ", ".join(quoted(k) for k in c.columns)
        present = " AND ".join(f"{quoted(k)} IS NOT NULL" for k in c.columns)
        return (f"_row IN (SELECT _row FROM (SELECT _row, count(*) OVER (PARTITION BY {keys}) AS n FROM curated "
                f"WHERE {present}) WHERE n > 1)")
    column = by_key[c.column]
    if c.kind == "value":
        return _value_condition(i, c, column)
    x = quoted(column.key)
    if c.kind == "compare":
        other = by_key[c.other_column]
        if other.data_type != column.data_type:
            return TypeMismatch(column=column.key, other_column=other.key, index=i, data_type=column.data_type,
                                other_type=other.data_type)
        if c.op not in COMPARE_OPERATORS[column.data_type]:
            return RuleBadOperatorForType(column=column.key, data_type=column.data_type, op=c.op, index=i,
                                          allowed=list(COMPARE_OPERATORS[column.data_type]))
        y = quoted(other.key)
        return f"{x} IS NOT NULL AND {y} IS NOT NULL AND {x} {BROKEN[c.op]} {y}"
    ref = next((r for r in allowed_references if r.feed_code == c.feed_code and r.element_key == c.element_key), None)
    if ref is None:
        return ReferenceNotAllowed(feed_code=c.feed_code, element_key=c.element_key, index=i)
    looked_up = by_key.get(ref.element_key)
    if looked_up is not None and looked_up.data_type != column.data_type:
        return TypeMismatch(column=column.key, other_column=ref.element_key, index=i, data_type=column.data_type,
                            other_type=looked_up.data_type)
    if ref not in references:
        references.append(ref)
    return f"{x} IS NOT NULL AND {x} NOT IN (SELECT value FROM {quoted(ref.table)})"


def compile_rule(spec: RuleSpec, columns: Sequence[RuleColumn],
                 allowed_references: Collection[RuleReference] = ()) -> CompiledRule | RuleSpecRefusal:
    if not spec.conditions:
        return RuleBadSpec(reason="a rule needs at least one condition")
    if len(spec.conditions) > MAX_CONDITIONS:
        return RuleBadSpec(reason=f"at most {MAX_CONDITIONS} conditions")
    by_key = {c.key: c for c in columns}
    used: list[str] = []
    references: list[RuleReference] = []
    broken: list[str] = []
    for i, condition in enumerate(spec.conditions):
        predicate = _condition(i, condition, by_key, allowed_references, used, references)
        if not isinstance(predicate, str):
            return predicate
        broken.append(f"({predicate})")
    joined = (" OR " if spec.combine == "all" else " AND ").join(broken)
    return CompiledRule(sql=f"SELECT _row FROM curated WHERE {joined}", element_keys=used, references=references,
                        spec=spec)
