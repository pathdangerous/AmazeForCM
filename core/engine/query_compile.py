"""The query compiler (phase 7.27, T1; plan docs/plans/phase-7.27.md, section 4). Pure: no session, no clock, no model.

compile_query() validates a QuerySpec against the product's columns and types and compiles it to parameterised, read-only SQL
over `standard_records` of one released load. The SQL text is built only from fixed fragments chosen by the operator and the
data type (the tables below); every column key, value and number is a bind parameter, so nothing a person or a model wrote is
ever part of the statement. Anything the spec cannot mean is a typed refusal, never an exception.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from core.domain.query import (BadOperatorForType, BadSpec, BadValue, Filter, QueryColumn, QuerySpec, UnknownColumn)

MAX_FILTERS, MAX_SORT, MAX_IN_VALUES, MAX_TEXT = 10, 3, 50, 200

_ORDERED = ("=", "!=", "<", "<=", ">", ">=", "between", "in", "is_null", "not_null")
ALLOWED_OPERATORS: dict[str, tuple[str, ...]] = {
    "string": ("=", "!=", "in", "contains", "starts_with", "is_null", "not_null"),
    "integer": _ORDERED, "decimal": _ORDERED, "date": _ORDERED, "datetime": _ORDERED,
    "boolean": ("=", "!=", "is_null", "not_null"),
}
_SQL_TYPE = {"integer": "bigint", "decimal": "numeric", "date": "date", "datetime": "timestamp", "boolean": "boolean"}
_COMPARE = {"=": "=", "!=": "<>", "<": "<", "<=": "<=", ">": ">", ">=": ">="}
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_INTEGER = re.compile(r"[+-]?\d{1,18}")


@dataclass(frozen=True)
class Compiled:
    """select_sql takes :limit and :offset besides params; count_sql takes params only."""

    select_sql: str
    count_sql: str
    params: dict[str, Any]
    keys: tuple[str, ...]  # the output columns, in the product's order
    labels: tuple[str, ...]
    data_types: tuple[str, ...]
    spec: QuerySpec  # the normalised spec (columns in the product's order)
    spec_hash: str


def spec_hash(spec: QuerySpec) -> str:
    return hashlib.sha256(json.dumps(spec.model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _cast(data_type: str, text: str) -> Any:
    """The text as a value of the column's type, or ValueError with the reason."""
    t = text.strip()
    if data_type == "string":
        if not t or len(t) > MAX_TEXT:
            raise ValueError(f"text must be 1 to {MAX_TEXT} characters")
        return t
    if data_type == "integer":
        if not _INTEGER.fullmatch(t):
            raise ValueError("not a whole number")
        return int(t)
    if data_type == "decimal":
        try:
            number = Decimal(t)
        except InvalidOperation:
            raise ValueError("not a number") from None
        if not number.is_finite() or abs(number.adjusted()) > 30:
            raise ValueError("not a usable number")
        return number
    if data_type == "date":
        if not _DATE.fullmatch(t):
            raise ValueError("not a date (use YYYY-MM-DD)")
        try:
            return date.fromisoformat(t)
        except ValueError:
            raise ValueError("not a real date (use YYYY-MM-DD)") from None
    if data_type == "datetime":
        try:
            moment = datetime.combine(date.fromisoformat(t), datetime.min.time()) if _DATE.fullmatch(t) \
                else datetime.fromisoformat(t)
        except ValueError:
            raise ValueError("not a date and time (use YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS)") from None
        return moment.astimezone(UTC).replace(tzinfo=None) if moment.tzinfo else moment
    if data_type == "boolean":
        if t.lower() not in ("true", "false"):
            raise ValueError('must be "true" or "false"')
        return t.lower() == "true"
    raise ValueError(f"unknown type {data_type}")  # pragma: no cover (the type comes from a closed Literal)


def _shape(op: str, flt: Filter) -> str | None:
    """Why the given value fields do not fit the operator, or None."""
    if op in ("is_null", "not_null"):
        given = flt.value is not None or flt.value2 is not None or flt.values
        return f'"{op}" takes no value' if given else None
    if op == "in":
        if flt.value is not None or flt.value2 is not None:
            return '"in" takes a list of values, not value or value2'
        if not 1 <= len(flt.values) <= MAX_IN_VALUES:
            return f'"in" needs 1 to {MAX_IN_VALUES} values'
        return None
    if flt.values:
        return f'"{op}" takes no list of values'
    if op != "between" and flt.value2 is not None:
        return f'"{op}" takes one value'
    return None


def _filter_sql(index: int, flt: Filter, data_type: str, params: dict[str, Any]) -> BadValue | BadSpec | str:
    """One filter as a SQL condition, filling params; a refusal when a value does not cast."""
    key, op = f"f{index}", flt.op
    params[key] = flt.column
    raw = f'("values" ->> CAST(:{key} AS text))'
    if op in ("is_null", "not_null"):
        return f"{raw} IS {'NOT ' if op == 'not_null' else ''}NULL"

    def value(text: str | None, name: str):
        if text is None:
            raise ValueError("a value is needed")
        params[name] = _cast(data_type, text)
        return name

    try:
        if op == "in":
            params[f"v{index}"] = [_cast(data_type, t) for t in flt.values]
        else:
            value(flt.value, f"v{index}")
            if op == "between":
                value(flt.value2, f"w{index}")
                if params[f"v{index}"] > params[f"w{index}"]:
                    return BadSpec(reason=f'filter {index + 1}: "between" needs the lower value first')
    except ValueError as exc:
        shown = next((t for t in (flt.value, flt.value2, *flt.values) if t is not None), None)
        return BadValue(column=flt.column, index=index, value=shown, reason=str(exc))
    v, w = f":v{index}", f":w{index}"
    if data_type == "string":
        low = f"lower({raw})"
        if op == "in":
            return f"{low} IN (SELECT lower(u) FROM unnest(CAST({v} AS text[])) AS u)"
        if op == "contains":
            return f"strpos({low}, lower(CAST({v} AS text))) > 0"
        if op == "starts_with":
            return f"starts_with({low}, lower(CAST({v} AS text)))"
        return f"{low} {_COMPARE[op]} lower(CAST({v} AS text))"
    sql_type = _SQL_TYPE[data_type]
    typed = f"CAST({raw} AS {sql_type})"
    if op == "in":
        return f"{typed} = ANY(CAST({v} AS {sql_type}[]))"
    if op == "between":
        return f"{typed} BETWEEN CAST({v} AS {sql_type}) AND CAST({w} AS {sql_type})"
    return f"{typed} {_COMPARE[op]} CAST({v} AS {sql_type})"


def compile_query(spec: QuerySpec, columns: Sequence[QueryColumn], *,
                  load_id: UUID) -> Compiled | UnknownColumn | BadOperatorForType | BadValue | BadSpec:
    by_key = {c.key: c for c in columns}
    if not spec.columns:
        return BadSpec(reason="a query needs at least one column")
    for i, key in enumerate(spec.columns):
        if key not in by_key:
            return UnknownColumn(column=key, where="columns", index=i)
    if len(set(spec.columns)) != len(spec.columns):
        return BadSpec(reason="a column can be chosen only once")
    if len(spec.filters) > MAX_FILTERS:
        return BadSpec(reason=f"at most {MAX_FILTERS} filters")
    params: dict[str, Any] = {"load_id": load_id}
    conditions: list[str] = []
    for i, flt in enumerate(spec.filters):
        column = by_key.get(flt.column)
        if column is None:
            return UnknownColumn(column=flt.column, where="filter", index=i)
        allowed = ALLOWED_OPERATORS[column.data_type]
        if flt.op not in allowed:
            return BadOperatorForType(column=flt.column, data_type=column.data_type, op=flt.op, index=i,
                                      allowed=list(allowed))
        problem = _shape(flt.op, flt)
        if problem:
            return BadSpec(reason=f"filter {i + 1}: {problem}")
        condition = _filter_sql(i, flt, column.data_type, params)
        if not isinstance(condition, str):
            return condition
        conditions.append(condition)
    if len(spec.sort) > MAX_SORT:
        return BadSpec(reason=f"at most {MAX_SORT} sort keys")
    order: list[str] = []
    for j, key in enumerate(spec.sort):
        if key.column not in by_key:
            return UnknownColumn(column=key.column, where="sort", index=j)
        if any(earlier.column == key.column for earlier in spec.sort[:j]):
            return BadSpec(reason="a column can be sorted on only once")
        params[f"s{j}"] = key.column
        raw = f'("values" ->> CAST(:s{j} AS text))'
        sql_type = _SQL_TYPE.get(by_key[key.column].data_type)
        expr = raw if sql_type is None else f"CAST({raw} AS {sql_type})"
        order.append(f"{expr} {'DESC' if key.direction == 'desc' else 'ASC'} NULLS LAST")

    chosen = [c for c in columns if c.key in set(spec.columns)]  # the product's order, whatever the chip order
    select = []
    for k, column in enumerate(chosen):
        params[f"c{k}"] = column.key
        select.append(f'"values" -> CAST(:c{k} AS text) AS c{k}')
    where = " AND ".join(["load_id = CAST(:load_id AS uuid)", *(f"({c})" for c in conditions)])
    normalised = spec.model_copy(update={"columns": [c.key for c in chosen]})
    return Compiled(
        select_sql=f"SELECT {', '.join(select)} FROM standard_records WHERE {where} "
                   f"ORDER BY {', '.join([*order, 'row_number'])} LIMIT :limit OFFSET :offset",
        count_sql=f"SELECT count(*) FROM standard_records WHERE {where}",
        params=params, keys=tuple(c.key for c in chosen), labels=tuple(c.label for c in chosen),
        data_types=tuple(c.data_type for c in chosen), spec=normalised, spec_hash=spec_hash(normalised))
