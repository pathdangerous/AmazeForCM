"""QuerySpec: a structured request for part of a data product (phase 7.27; plan docs/plans/phase-7.27.md, section 3).

The spec is the only thing a model may propose and the only thing the compiler (core/engine/query_compile.py) accepts: there is
no SQL anywhere in it. It is also an agent's output schema, so it follows Azure's strict mode: every property is required (a
nullable one is `X | None`), nothing has a bound or a default, and no limit is written here; the compiler enforces the limits.
A value is always text on the wire; the compiler casts it to the column's type.
"""

from __future__ import annotations

from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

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


# ---- the QueryBuilderAgent's input and output (T2)


class ColumnBrief(BaseModel):
    """One column of the product as the agent sees it: its words, its type and, for a text column that holds only a few
    short values, those values (the agent may use one only exactly as written)."""

    model_config = ConfigDict(extra="forbid")

    key: str
    label: str
    definition: str
    data_type: DataType
    unit: str | None
    values: list[str]


class ProductBrief(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    name: str
    description: str


class QueryBuilderInput(BaseModel):
    """Everything here is sent to the model as JSON (agents/prompt_loader.render_input). The asker's id is not: it is
    excluded from every dump, and only to_proposals() reads it, to name who may decide the proposal."""

    model_config = ConfigDict(extra="forbid")

    request: str
    product: ProductBrief
    columns: list[ColumnBrief]
    asked_by: str = Field(exclude=True)


class QueryBuilderOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    spec: QuerySpec
    notes: list[str]  # what could not be mapped, shown above the chips


# ---- the compiler's typed refusals (CLAUDE.md rule 3); the run step adds its own in phase 7.27 T3


class QueryProductNotFound(StepResult):
    outcome: Literal["product_not_found"] = "product_not_found"
    code: str


class QueryNotEntitled(StepResult):
    outcome: Literal["not_entitled"] = "not_entitled"
    route: str


class NoReleasedData(StepResult):
    outcome: Literal["no_released_data"] = "no_released_data"


class TooManyRows(StepResult):
    """A download of more rows than QUERY_MAX_ROWS: nothing is written; the user is told the count and to ask for a part."""

    outcome: Literal["too_many_rows"] = "too_many_rows"
    matches: int
    limit: int


class TimedOut(StepResult):
    outcome: Literal["timed_out"] = "timed_out"
    seconds: int


class NotYourQuery(StepResult):
    """Only the person who asked decides a query proposal (code only, like decide_scope())."""

    outcome: Literal["not_your_query"] = "not_your_query"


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
