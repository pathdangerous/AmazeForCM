"""Step 09, validation rules (phase 6 plan, assumptions 5, 7, 8, 10 and 11; section 7).

A rule is one SQL SELECT over the table `curated` (one column per mapped element key, plus `_row`) that returns the
`_row` of every row that breaks it. The agent sees a small input: per mapped element its type, null rate, distinct
count and at most 5 rule templates that fit it (core/steps/rule_candidates.py), never the whole glossary and never
the SQL of the rules the feed has. Code, not the agent, fills the back-test and the verdict of each rule it
answers with (Agent.run(after_answer=...)).
"""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from core.domain.common import NonBlank, SnakeName
from core.domain.glossary import DataType
from core.domain.transformation import Transformation

Verdict = Literal["kept", "returned", "refused"]
MAX_TEMPLATES = 5  # per element
MAX_FEED_TEMPLATES = 6  # phase 7.42b: a security master's five one_row_per offers and one_identifier
MAX_KNOWN_KEYS = 20  # the keys of the feed's current and pending rules sent to the agent
MAX_SHARE = 0.5  # a rule that flags more than this share of the history is returned (assumption 10)


class RuleReference(BaseModel):
    """Phase 7.32b: a feed's element a rule reads, as the read-only table `ref_<feed_code>_<element_key>` (column `value`: the
    element's distinct values in that feed's latest released load, read by code before the sandbox is locked)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    feed_code: SnakeName
    element_key: SnakeName

    @property
    def table(self) -> str:
        return f"ref_{self.feed_code}_{self.element_key}"


def _empty(value: list) -> bool:
    return not value


def _none(value: object) -> bool:
    return value is None


class RuleTemplateOffer(BaseModel):
    """One rule a template makes for these elements: the agent may use it as it is or write its own."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    template: str  # present, not_negative, in_whole_lots, not_in_future, one_row_per_key; exists_in_feed (7.32b, people only);
    # fixed_length, one_row_per (7.42)
    rule_key: SnakeName
    description: NonBlank
    sql: NonBlank
    element_keys: list[str]
    references: list[RuleReference] = Field(default_factory=list, exclude_if=_empty)  # 7.32b: left out when none


class RuleCandidateElement(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source_field: str  # the file column the element is mapped from (the back-test needs it)
    key: str
    data_type: DataType
    null_rate: float | None
    distinct_count: int | None
    templates: list[RuleTemplateOffer] = Field(max_length=MAX_TEMPLATES)


class LoadHistoryItem(BaseModel):
    """One of the feed's own past scheduled loads: where its file is in the store, never its content."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    label: str  # "load <received date>"
    file_ref: str


class RuleRecommenderInput(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    feed_id: UUID
    feed_code: str
    source_name: str
    elements: list[RuleCandidateElement]
    feed_templates: list[RuleTemplateOffer] = Field(max_length=MAX_FEED_TEMPLATES)  # rules over several elements
    existing_keys: list[str] = Field(max_length=MAX_KNOWN_KEYS)  # current and pending rules: keys only
    # Phase 7.13: every current and pending key, for code's own refusal (existing_keys is cut to MAX_KNOWN_KEYS for the
    # model); left out of what the model is sent and what is stored, as transformations is.
    known_keys: list[str] = Field(default_factory=list, exclude=True)
    rejected_keys: list[str]  # rules a steward or checker rejected: not proposed again
    mapping_ids: list[UUID]  # the mappings the input was built from
    connector: str | None  # how the feed's source and its history are read
    history: list[str]  # source refs of the synthetic past deliveries (empty: not back-tested)
    # Phase 7: the feed's newest scheduled loads that completed all four stages, read from the blob store.
    load_history: list[LoadHistoryItem] = Field(default_factory=list)
    # Phase 7.8, task 5.3b: the feed's latest fetched file (the one the profile was made from), so that a first
    # onboarding, with no past load, still has history to back-test on.
    current_file: LoadHistoryItem | None = None
    # Phase 7.8, task 4.3: the feed's approved transformations. Code reads the history through them (as the engine
    # would load it); the model is not told, so the field is left out of what it is sent and what is stored.
    transformations: list[Transformation] = Field(default_factory=list, exclude=True)
    profile_actions: list[dict[str, Any]] = Field(default_factory=list)  # T1: selected profile actions
    # Phase 7.32b: for a person's rule only (manual_rule_input fills them): the references each rule key declares and what
    # they read (core/engine/references.py, by table). Never sent to the model nor stored, as transformations is.
    declared_references: dict[str, list[RuleReference]] = Field(default_factory=dict, exclude=True)
    reference_tables: dict[str, Any] = Field(default_factory=dict, exclude=True)


class Delivery(BaseModel):
    """What one rule did on one past delivery, or why the delivery was left out."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    label: str
    rows: int
    flagged: int
    excluded: str | None = None  # the reason, when the delivery could not be curated


class Backtest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    status: Literal["ran", "not_back_tested"]
    total_rows: int = 0
    flagged_rows: int = 0
    share: float | None = None
    deliveries: list[Delivery] = Field(default_factory=list)


class ProposedRule(BaseModel):
    """What the agent answers; verdict, reason and backtest are filled by code and left empty by the agent."""

    model_config = ConfigDict(extra="forbid")

    rule_key: SnakeName
    description: NonBlank
    sql: NonBlank
    element_keys: list[str]
    template: str | None = None
    verdict: Verdict | None = None
    reason: str | None = None
    backtest: Backtest | None = None


class RuleRecommenderOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rules: list[ProposedRule]


class RuleProposalPayload(BaseModel):
    """The payload of a `rule` proposal. rule_key, sql, description and references (7.32b, migration 0050) are what
    trg_rules_b_matches_proposal compares the rules row with. `references` is left out when empty, so an agent's payload
    is what it was."""

    model_config = ConfigDict(extra="forbid")

    rule_key: SnakeName
    sql: NonBlank
    description: NonBlank
    element_keys: list[str]
    template: str | None
    backtest: Backtest
    references: list[RuleReference] = Field(default_factory=list, exclude_if=_empty)
    # Phase 7.38: a rule built from words: the spec code compiled `sql` from, whether the person changed the agent's spec, and
    # the rule_spec proposal it came from. Left out when absent, so every other rule payload is what it was.
    spec: dict[str, Any] | None = Field(default=None, exclude_if=_none)
    spec_edited: bool | None = Field(default=None, exclude_if=_none)
    built_from: UUID | None = Field(default=None, exclude_if=_none)
