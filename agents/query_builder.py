"""QueryBuilderAgent (phase 7.27, T2; A2, approver: the requester; plan docs/plans/phase-7.27.md, section 8).

Proposes a QuerySpec for one product from the user's words and the product's dictionary. The answer is only a structure: there is
no SQL in its schema, and the compiler (core/engine/query_compile.py) is the only thing that turns a spec into SQL. Before a person
sees the answer, code normalises it: a column, operator or value that cannot be used is dropped and said in the notes, so what is
shown always compiles or says why not. One `query_spec` proposal per run; only the person who asked may decide it.
"""

from __future__ import annotations

from uuid import UUID

from agents.base import Agent, AgentProposal
from core.domain.query import (BadOperatorForType, BadSpec, BadValue, Filter, QueryBuilderInput, QueryBuilderOutput,
                               QueryColumn, QuerySpec, SortKey, UnknownColumn)
from core.engine.query_compile import MAX_FILTERS, MAX_SORT, Compiled, compile_query

MAX_NOTES, MAX_NOTE_LENGTH = 10, 300
_NO_LOAD = UUID(int=0)  # a filter is checked on its own; nothing is executed here
_NULL_OPS = ("is_null", "not_null")


def _clean(flt: Filter) -> Filter:
    """A model sometimes fills a field the operator does not use; that is cleared rather than refused."""
    if flt.op in _NULL_OPS:
        return flt.model_copy(update={"value": None, "value2": None, "values": []})
    if flt.op == "in":
        return flt.model_copy(update={"value": None, "value2": None})
    if flt.op == "between":
        return flt.model_copy(update={"values": []})
    return flt.model_copy(update={"value2": None, "values": []})


def normalise(agent_input: QueryBuilderInput, output: QueryBuilderOutput) -> tuple[QuerySpec, list[str]]:
    columns = [QueryColumn(key=c.key, label=c.label, data_type=c.data_type) for c in agent_input.columns]
    by_key = {c.key: c for c in columns}
    notes = [n.strip()[:MAX_NOTE_LENGTH] for n in output.notes if n.strip()]

    chosen: list[str] = []
    for key in output.spec.columns:
        if key not in by_key:
            notes.append(f'Could not use column "{key}": it is not in this product.')
        elif key not in chosen:
            chosen.append(key)
    if not chosen:
        chosen = [c.key for c in columns]
        notes.append("No usable column was asked for, so every column is shown.")

    filters: list[Filter] = []
    for flt in output.spec.filters:
        flt = _clean(flt)
        if len(filters) >= MAX_FILTERS:
            notes.append(f"Only the first {MAX_FILTERS} filters were kept.")
            break
        refusal = compile_query(QuerySpec(columns=chosen[:1], filters=[flt], sort=[]), columns, load_id=_NO_LOAD)
        if isinstance(refusal, Compiled):
            filters.append(flt)
        elif isinstance(refusal, UnknownColumn):
            notes.append(f'Could not use a filter on "{flt.column}": it is not in this product.')
        else:
            label = by_key[flt.column].label
            if isinstance(refusal, BadOperatorForType):
                why = f'"{flt.op}" is not allowed for a {refusal.data_type} column'
            elif isinstance(refusal, (BadValue, BadSpec)):
                why = refusal.reason
            else:  # pragma: no cover (the compiler's refusals are these four)
                why = "it cannot be used"
            notes.append(f"Could not use the filter on {label}: {why}.")

    sort: list[SortKey] = []
    for key in output.spec.sort:
        if key.column not in by_key:
            notes.append(f'Could not use a sort on "{key.column}": it is not in this product.')
        elif any(s.column == key.column for s in sort) or len(sort) >= MAX_SORT:
            notes.append(f'Could not use the sort on {by_key[key.column].label}: at most {MAX_SORT} different columns.')
        else:
            sort.append(key)
    return QuerySpec(columns=chosen, filters=filters, sort=sort), notes[:MAX_NOTES]


class QueryBuilderAgent(Agent):
    name = "QueryBuilderAgent"
    prompt_id = "query_builder"
    autonomy = "A2"
    approver_roles = ("requester",)
    input_schema = QueryBuilderInput
    output_schema = QueryBuilderOutput

    def to_proposals(self, agent_input: QueryBuilderInput, output: QueryBuilderOutput) -> list[AgentProposal]:
        spec, notes = normalise(agent_input, output)
        payload = {"product_code": agent_input.product.code, "asked_by": agent_input.asked_by,
                   "request": agent_input.request, "spec": spec.model_dump(mode="json"), "notes": notes}
        return [AgentProposal(kind="query_spec", payload=payload)]
