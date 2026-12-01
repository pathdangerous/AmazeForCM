"""Get this data (phase 7.27; plan docs/plans/phase-7.27.md, section 5): the query builder, runs and saved queries for the
consumer-ui. The endpoint owns the transaction. A typed refusal of a step is an HTTP answer here and nowhere else:
not entitled is 403 with the route, an unknown product or nothing released is 404, each with its `outcome`.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy.orm import Session

from agents.query_builder import QueryBuilderAgent
from apps.api.deps import current_user, get_db_session, get_identity_port, get_query_builder_agent, requester_user
from apps.api.transactions import in_transaction as _in_transaction
from apps.api.transactions import read as _read
from core.domain.query import NoReleasedData, NotYourQuery, QueryNotEntitled, QueryProductNotFound
from core.steps.query_propose import (REQUEST_LENGTH, QueryForm, QueryNotAllowed, QueryProposed, QueryRejected, propose_input,
                                      query_form, record_proposal, reject_proposal)
from ports.identity import Identity, User

router = APIRouter(prefix="/api/consumer", tags=["consumer-query"])

DbSession = Annotated[Session, Depends(get_db_session)]
AnyUser = Annotated[User, Depends(current_user)]
Requester = Annotated[User, Depends(requester_user)]
IdentityPort = Annotated[Identity, Depends(get_identity_port)]
Builder = Annotated[QueryBuilderAgent, Depends(get_query_builder_agent)]


def refuse(result) -> None:
    """The typed refusals every product endpoint shares, as HTTP."""
    if isinstance(result, QueryProductNotFound):
        raise HTTPException(status_code=404, detail={"outcome": "product_not_found", "code": result.code})
    if isinstance(result, QueryNotEntitled):
        raise HTTPException(status_code=403, detail={"outcome": "not_entitled", "route": result.route})
    if isinstance(result, NoReleasedData):
        raise HTTPException(status_code=404, detail={"outcome": "no_released_data"})


class ProposeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=REQUEST_LENGTH)]


@router.get("/products/{code}/query/form", response_model=QueryForm)
def get_form(code: str, session: DbSession, user: AnyUser, identity: IdentityPort) -> QueryForm:
    result = _read(session, lambda: query_form(session, code=code, user=user, identity=identity))
    refuse(result)
    return result


@router.post("/products/{code}/query/propose", response_model=QueryProposed)
def propose(code: str, body: ProposeBody, session: DbSession, user: Requester, identity: IdentityPort,
            agent: Builder) -> QueryProposed:
    """Entitlement first, then the model (the repository pattern: read, end the transaction, call, lock and check again,
    write). Nothing runs: the person confirms or edits the spec, then runs it."""
    agent_input = _read(session, lambda: propose_input(session, code=code, user=user, identity=identity, request=body.request))
    refuse(agent_input)
    try:
        return _in_transaction(session, lambda: record_proposal(session, agent=agent, agent_input=agent_input, user=user,
                                                                 identity=identity))
    except QueryNotAllowed as exc:
        refuse(exc.refusal)
        raise


@router.post("/products/{code}/query/proposals/{proposal_id}/reject", response_model=QueryRejected)
def start_over(code: str, proposal_id: UUID, session: DbSession, user: Requester) -> QueryRejected:
    result = _in_transaction(session, lambda: reject_proposal(session, proposal_id=proposal_id, user=user))
    if isinstance(result, NotYourQuery):  # another person's proposal: its existence is hidden
        raise HTTPException(status_code=404, detail="Not found")
    return result
