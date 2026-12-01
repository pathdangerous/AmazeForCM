"""The query builder's first half (phase 7.27, T2; plan docs/plans/phase-7.27.md, sections 5 and 8): the form the person builds a
query on, the QueryBuilderAgent's proposal, and "Start over".

query_form()      read only: the product's columns with what each may be asked, and the few values a text column holds.
propose_input()   read only: the agent's input. The request, the dictionary and the hint values are read only after the
                  entitlement check passes; the asker's id stays out of everything the model is sent.
record_proposal() the model call (the repository pattern: the caller reads, ends that transaction, then calls this), a second
                  entitlement check in before_write (a grant revoked during the call writes nothing), then the proposal.
reject_proposal() the person who asked starts over: the pending proposal is rejected.
No model call here besides the agent's own; no query is run by any of this.
"""

from __future__ import annotations

from typing import Literal, Protocol
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy.orm import Session

from core.domain.query import (ColumnBrief, NoReleasedData, NotYourQuery, ProductBrief, QueryBuilderInput, QueryNotEntitled,
                               QueryProductNotFound, QuerySpec)
from core.domain.sourcing import AgentRun
from core.engine.query_compile import ALLOWED_OPERATORS
from core.repositories.standard_records import StandardRecordRepository
from core.repositories.proposals import ProposalRepository
from core.steps.errors import StepInputError
from core.steps.product_page import IdentityLike
from core.steps.query_context import ProductContext, Refusal, product_context
from core.steps.result import StepResult
from ports.identity.base import User

REQUEST_LENGTH = 500


class RunsAgent(Protocol):
    def run(self, session: Session, agent_input: BaseModel, *, before_write=None) -> AgentRun: ...


class QueryNotAllowed(Exception):
    """Entitlement or the release changed while the model was answering; nothing is written (the router answers it as the
    typed refusal it carries)."""

    def __init__(self, refusal: Refusal):
        super().__init__(refusal.outcome)
        self.refusal = refusal


class FormColumn(BaseModel):
    key: str
    label: str
    definition: str
    data_type: str
    unit: str | None
    operators: list[str]  # what a filter on this column may use (by its type)
    values: list[str]  # the few values a text column holds, to suggest; empty for any other column


class QueryForm(StepResult):
    outcome: Literal["query_form"] = "query_form"
    code: str
    name: str
    columns: list[FormColumn]


class QueryProposed(StepResult):
    outcome: Literal["query_proposed"] = "query_proposed"
    proposal_id: UUID
    log_id: UUID
    spec: QuerySpec
    notes: list[str]


class QueryRejected(StepResult):
    outcome: Literal["query_rejected"] = "query_rejected"


def _hints(session: Session, context: ProductContext) -> dict[str, list[str]]:
    text_keys = [c.key for c in context.columns if c.data_type == "string"]
    return StandardRecordRepository(session).low_cardinality_values(context.load.id, text_keys)


def query_form(session: Session, *, code: str, user, identity: IdentityLike | None = None) -> QueryForm | Refusal:
    context = product_context(session, code=code, user=user, identity=identity)
    if not isinstance(context, ProductContext):
        return context
    hints = _hints(session, context)
    return QueryForm(code=code, name=context.product.name, columns=[
        FormColumn(key=c.key, label=c.label, definition=context.elements[c.key].definition, data_type=c.data_type,
                   unit=getattr(context.elements[c.key], "unit", None) or None,
                   operators=list(ALLOWED_OPERATORS[c.data_type]), values=hints.get(c.key, []))
        for c in context.columns])


def propose_input(session: Session, *, code: str, user: User, identity: IdentityLike | None,
                  request: str) -> QueryBuilderInput | Refusal:
    request = request.strip()
    if not request or len(request) > REQUEST_LENGTH:
        raise StepInputError(f"The request must be 1 to {REQUEST_LENGTH} characters")
    context = product_context(session, code=code, user=user, identity=identity)
    if not isinstance(context, ProductContext):
        return context
    hints = _hints(session, context)
    return QueryBuilderInput(
        request=request, asked_by=user.id,
        product=ProductBrief(code=code, name=context.product.name, description=context.product.description),
        columns=[ColumnBrief(key=c.key, label=c.label, definition=context.elements[c.key].definition, data_type=c.data_type,
                             unit=getattr(context.elements[c.key], "unit", None) or None, values=hints.get(c.key, []))
                 for c in context.columns])


def record_proposal(session: Session, *, agent: RunsAgent, agent_input: QueryBuilderInput, user: User,
                    identity: IdentityLike | None) -> QueryProposed:
    def check_again(s: Session) -> None:
        again = product_context(s, code=agent_input.product.code, user=user, identity=identity)
        if not isinstance(again, ProductContext):
            raise QueryNotAllowed(again)

    run = agent.run(session, agent_input, before_write=check_again)
    if len(run.proposals) != 1 or run.proposals[0].kind != "query_spec":
        raise ValueError("The query builder expects exactly one query_spec proposal from the agent")
    proposal = run.proposals[0]
    return QueryProposed(proposal_id=proposal.id, log_id=run.log_id, spec=QuerySpec.model_validate(proposal.payload["spec"]),
                         notes=list(proposal.payload["notes"]))


def reject_proposal(session: Session, *, proposal_id: UUID, user: User) -> QueryRejected | NotYourQuery:
    proposals = ProposalRepository(session)
    proposal = proposals.lock(proposal_id)
    if proposal.kind != "query_spec" or proposal.payload.get("asked_by") != user.id:
        return NotYourQuery()
    proposals.record_decision(proposal_id, user=user, decision="rejected", note="started over")
    return QueryRejected()
