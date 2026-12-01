"""QuerySpec: a structured request for part of a data product (phase 7.27; plan docs/plans/phase-7.27.md, section 3).

The spec is the only thing a model may propose and the only thing the compiler (core/engine/query_compile.py) accepts: there is
no SQL anywhere in it. It is also an agent's output schema, so it follows Azure's strict mode: every property is required (a
nullable one is `X | None`), nothing has a bound or a default, and no limit is written here; the compiler enforces the limits.
A value is always text on the wire; the compiler casts it to the column's type.
"""

from __future__ import annotations

from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict

from core.domain.glossary import DataType
from core.steps.result import StepResult

Operator = Literal["=", "!=", "<", "<=", ">", ">=", "between", "in", "contains", "starts_with", "is_null", "not_null"]
OPERATORS: tuple[str, ...] = get_args(Operator)


class Filter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    column: str  # an element key of the product
    op: Operator
    value: str | None  # the one value (the lower end of `between`), as text
    value2: str | None  # the upper end of `between`, else null
    values: list[str]  # for `in`, else empty


class SortKey(BaseModel):
    model_config = ConfigDict(extra="forbid")

    column: str
    direction: Literal["asc", "desc"]


class QuerySpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    columns: list[str]  # element keys; at least one; shown in the product's own order
    filters: list[Filter]  # all must hold
    sort: list[SortKey]  # then the file's row order


class QueryColumn(BaseModel):
    """What the compiler needs to know of one column of the product, in the product's order."""

    model_config = ConfigDict(frozen=True)

    key: str
    label: str
    data_type: DataType


# ---- the compiler's typed refusals (CLAUDE.md rule 3); the run step adds its own in phase 7.27 T3


class UnknownColumn(StepResult):
    outcome: Literal["unknown_column"] = "unknown_column"
    column: str
    where: Literal["columns", "filter", "sort"]
    index: int


class BadOperatorForType(StepResult):
    outcome: Literal["bad_operator_for_type"] = "bad_operator_for_type"
    column: str
    data_type: str
    op: str
    index: int  # the filter's place
    allowed: list[str]


class BadValue(StepResult):
    outcome: Literal["bad_value"] = "bad_value"
    column: str
    index: int  # the filter's place
    value: str | None
    reason: str


class BadSpec(StepResult):
    outcome: Literal["bad_spec"] = "bad_spec"
    reason: str
