"""RuleSpec: a validation rule as a structure, never as SQL (phase 7.38; plan docs/plans/phase-7.38.md, section 4).

The spec is the only thing the RuleBuilderAgent may propose and the only thing the rule compiler (core/engine/rule_compile.py)
accepts. Like 7.27's QuerySpec it is also an agent's output schema, so it follows Azure's strict mode: every property is
required (a nullable one is `X | None`), nothing has a bound or a default, and no limit is written here; the compiler enforces
the limits. A value is always text on the wire; the compiler checks it against the column's type.
"""

from __future__ import annotations

from typing import Literal, get_args

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from core.domain.glossary import DataType
from core.domain.rules import RuleReference
from core.steps.result import StepResult

ConditionKind = Literal["value", "compare", "one_row_per", "exists_in"]
# 7.27's operators (by type, core/engine/query_compile.ALLOWED_OPERATORS) plus multiple_of (integer and decimal only)
RuleOperator = Literal["=", "!=", "<", "<=", ">", ">=", "between", "in", "contains", "starts_with", "is_null", "not_null",
                       "multiple_of"]
RULE_OPERATORS: tuple[str, ...] = get_args(RuleOperator)
COMPARISONS: tuple[str, ...] = ("=", "!=", "<", "<=", ">", ">=")
MAX_RULE_ELEMENTS = 100  # mapped elements sent to the RuleBuilderAgent (plan, assumption A9)


class Condition(BaseModel):
    """One condition a good row meets. Which fields a kind uses (every other field is null or an empty list):

    value        column, op, and value (one value; the lower end of `between`), value2 (the upper end of `between`) or
                 values (for `in`); `is_null` and `not_null` take none
    compare      column, op (=, !=, <, <=, >, >=) and other_column: `column op other_column`
    one_row_per  columns: together they appear in one row only
    exists_in    column, feed_code and element_key: the value is among that feed's released values of the element
    """

    model_config = ConfigDict(extra="forbid")

    kind: ConditionKind
    column: str | None
    op: RuleOperator | None
    value: str | None
    value2: str | None
    values: list[str]
    other_column: str | None
    columns: list[str]
    feed_code: str | None
    element_key: str | None


class RuleSpec(BaseModel):
    """The condition a GOOD row meets; the rule flags every row that breaks it.

    combine "all": a good row meets every condition, so a row is flagged when it breaks any of them. combine "any": a good
    row meets at least one, so a row is flagged when it breaks every one of them.

    Null policy: a missing (empty) value passes every condition except is_null ("must be empty")
    and not_null ("must be present"). A comparison passes when either column is empty; one_row_per never flags a row with
    an empty key column.
    """

    model_config = ConfigDict(extra="forbid")

    combine: Literal["all", "any"]
    conditions: list[Condition]


class RuleColumn(BaseModel):
    """What the compiler needs to know of one mapped element of the feed: its key (the column of `curated`) and its type."""

    model_config = ConfigDict(frozen=True)

    key: str
    data_type: DataType


# ---- the RuleBuilderAgent's input and output (T2)


class ElementBrief(BaseModel):
    """One mapped element of the feed as the agent sees it: its words and its type and, only when SEND_SAMPLE_VALUES is true,
    up to 5 values of a text column from the latest profile (the agent may use one only exactly as written)."""

    model_config = ConfigDict(extra="forbid")

    key: str
    name: str
    definition: str
    data_type: DataType
    unit: str | None
    values: list[str]


class RuleBuilderInput(BaseModel):
    """Everything here is sent to the model as JSON (agents/prompt_loader.render_input) except the two excluded fields, which
    only code reads: who asked (who may decide the proposal) and the feed's id."""

    model_config = ConfigDict(extra="forbid")

    request: str
    feed_code: str
    feed_name: str
    elements: list[ElementBrief]  # only the feed's own mapped elements, never glossary candidates
    references: list[RuleReference]  # what an exists_in may name: 7.32b's offers for this feed
    asked_by: str = Field(exclude=True)
    feed_id: UUID = Field(exclude=True)
    mapping_ids: list[UUID] = Field(default_factory=list, exclude=True)  # checked again before the proposal is written
    elements_cut: int = Field(default=0, exclude=True)  # mapped elements over the limit, left out (said in a note)


class RuleBuilderOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    spec: RuleSpec
    rule_key: str  # a suggestion: lower-case words joined by underscores
    description: str  # a suggestion: one sentence a person reads
    notes: list[str]  # what could not be mapped, shown above the chips


# ---- the compiler's typed refusals (CLAUDE.md rule 3). `index` is the condition's place in the spec, from 0.


class RuleUnknownColumn(StepResult):
    outcome: Literal["unknown_column"] = "unknown_column"
    column: str
    index: int


class RuleBadOperatorForType(StepResult):
    outcome: Literal["bad_operator_for_type"] = "bad_operator_for_type"
    column: str
    data_type: str
    op: str
    index: int
    allowed: list[str]


class RuleBadValue(StepResult):
    outcome: Literal["bad_value"] = "bad_value"
    column: str
    index: int
    value: str | None
    reason: str


class TypeMismatch(StepResult):
    outcome: Literal["type_mismatch"] = "type_mismatch"
    column: str
    other_column: str  # the other column of a comparison, or the element an exists_in looks the value up in
    index: int
    data_type: str
    other_type: str


class RuleBadSpec(StepResult):
    outcome: Literal["bad_spec"] = "bad_spec"
    reason: str


class ReferenceNotAllowed(StepResult):
    """An exists_in that names another feed's element the feed is not offered (7.32b's reference_offers())."""

    outcome: Literal["reference_not_allowed"] = "reference_not_allowed"
    feed_code: str
    element_key: str
    index: int


RuleSpecRefusal = (RuleUnknownColumn | RuleBadOperatorForType | RuleBadValue | TypeMismatch | RuleBadSpec
                   | ReferenceNotAllowed)
