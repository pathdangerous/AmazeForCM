"""RuleBuilderAgent (phase 7.38, T2; A2, approver: the data steward who asked; plan docs/plans/phase-7.38.md, section 5).

Proposes a RuleSpec for one feed from a person's words and the feed's mapped elements. The answer is only a structure: there is
no SQL in its schema, and the rule compiler (core/engine/rule_compile.py) is the only thing that turns a spec into SQL. Before a
person sees the answer, code normalises it as the QueryBuilderAgent's is: a condition that cannot be used (an unknown column, an
operator its type does not allow, a value that does not fit, a reference the feed is not offered) is dropped and said in the
notes, so what is shown always compiles or says why not. One `rule_spec` proposal per run; only the person who asked decides it,
when they add the rule or abandon it.
"""

from __future__ import annotations

import re

from agents.base import Agent, AgentProposal
from core.domain.rule_spec import (MAX_RULE_ELEMENTS, Condition, ReferenceNotAllowed, RuleBadOperatorForType, RuleBadSpec, RuleBadValue,
                                   RuleBuilderInput, RuleBuilderOutput, RuleColumn, RuleSpec, RuleUnknownColumn, TypeMismatch)
from core.engine.rule_compile import MAX_CONDITIONS, CompiledRule, compile_rule

MAX_NOTES, MAX_NOTE_LENGTH, MAX_DESCRIPTION = 10, 300, 200
FALLBACK_KEY = "described_rule"
_NO_VALUE = ("is_null", "not_null")


def _clean(c: Condition) -> Condition:
    """A model sometimes fills a field the kind or operator does not use; that is cleared rather than refused."""
    if c.kind == "value":
        keep = {"value": None, "value2": None, "values": []} if c.op in _NO_VALUE else \
            {"value": None, "value2": None} if c.op == "in" else {"values": []} if c.op == "between" else \
            {"value2": None, "values": []}
        return c.model_copy(update={**keep, "other_column": None, "columns": [], "feed_code": None, "element_key": None})
    if c.kind == "compare":
        return c.model_copy(update={"value": None, "value2": None, "values": [], "columns": [], "feed_code": None,
                                    "element_key": None})
    if c.kind == "one_row_per":
        return c.model_copy(update={"column": None, "op": None, "value": None, "value2": None, "values": [],
                                    "other_column": None, "feed_code": None, "element_key": None})
    return c.model_copy(update={"op": None, "value": None, "value2": None, "values": [], "other_column": None, "columns": []})


def _why(refusal) -> str:
    if isinstance(refusal, RuleUnknownColumn):
        return f'"{refusal.column}" is not a column of this feed'
    if isinstance(refusal, RuleBadOperatorForType):
        return f'"{refusal.op}" is not allowed for a {refusal.data_type} column'
    if isinstance(refusal, TypeMismatch):
        return f"{refusal.column} ({refusal.data_type}) and {refusal.other_column} ({refusal.other_type}) are not one type"
    if isinstance(refusal, ReferenceNotAllowed):
        return f"{refusal.element_key} of {refusal.feed_code} is not data this feed may read"
    if isinstance(refusal, (RuleBadValue, RuleBadSpec)):
        return refusal.reason
    return "it cannot be used"  # pragma: no cover (the compiler's refusals are the six above)


def snake_key(text: str) -> str:
    key = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return key if re.fullmatch(r"[a-z][a-z0-9_]*", key) else FALLBACK_KEY


def sentence(text: str) -> str:
    text = " ".join(text.split())[:MAX_DESCRIPTION].rstrip(".")
    return f"{text[:1].upper()}{text[1:]}." if text else ""


def normalise(agent_input: RuleBuilderInput, output: RuleBuilderOutput) -> tuple[RuleSpec, str, str, list[str]]:
    columns = [RuleColumn(key=e.key, data_type=e.data_type) for e in agent_input.elements]
    notes = [n.strip()[:MAX_NOTE_LENGTH] for n in output.notes if n.strip()]
    if agent_input.elements_cut:
        notes.insert(0, f"Only the first {MAX_RULE_ELEMENTS} mapped columns were offered to the agent; "
                        f"{agent_input.elements_cut} were left out.")
    kept: list[Condition] = []
    for raw in output.spec.conditions:
        if len(kept) >= MAX_CONDITIONS:
            notes.append(f"Only the first {MAX_CONDITIONS} conditions were kept.")
            break
        condition = _clean(raw)
        refusal = compile_rule(RuleSpec(combine="all", conditions=[condition]), columns, agent_input.references)
        if isinstance(refusal, CompiledRule):
            kept.append(condition)
        else:
            notes.append(f"Could not use a condition on {raw.column or ', '.join(raw.columns) or 'no column'}: "
                         f"{_why(refusal)}.")
    description = sentence(output.description) or sentence(agent_input.request)
    return (RuleSpec(combine=output.spec.combine, conditions=kept), snake_key(output.rule_key), description,
            notes[:MAX_NOTES])


class RuleBuilderAgent(Agent):
    name = "RuleBuilderAgent"
    prompt_id = "rule_builder"
    autonomy = "A2"
    approver_roles = ("data_steward",)
    input_schema = RuleBuilderInput
    output_schema = RuleBuilderOutput

    def to_proposals(self, agent_input: RuleBuilderInput, output: RuleBuilderOutput) -> list[AgentProposal]:
        spec, rule_key, description, notes = normalise(agent_input, output)
        payload = {"feed_id": str(agent_input.feed_id), "feed_code": agent_input.feed_code, "asked_by": agent_input.asked_by,
                   "request": agent_input.request, "spec": spec.model_dump(mode="json"), "rule_key": rule_key,
                   "description": description, "notes": notes}
        return [AgentProposal(kind="rule_spec", payload=payload)]
