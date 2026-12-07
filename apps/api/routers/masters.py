"""Phase 7.37a: the Masters page (plan docs/plans/phase-7.37a.md, A19); phase 7.37b: its match conflicts. No model call.

GET  /api/amaze/masters/securities?q=              any backend role: securities_listed.
GET  /api/amaze/masters/securities/{internal_id}    any backend role: security_shown; 404 (security_not_found).
GET  /api/amaze/masters/conflicts?status=open|decided  any backend role: conflicts_listed.
POST /api/amaze/masters/conflicts/{id}/decision     the backend team: conflict_decided; 404 conflict_not_found, 409
                                                    conflict_already_decided, 422 choice_not_offered.
GET  /api/amaze/masters/gold-rules                 any backend role: gold_rules_shown (phase 7.37c).
POST /api/amaze/masters/gold-rules                 the backend team: gold_rules_saved or gold_rules_unchanged; 422
                                                    unknown_element, unknown_provider, duplicate_provider.
"""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from apps.api.deps import backend_team_user, backend_user, get_db_session
from apps.api.transactions import in_transaction, read
from core.steps.gold_rules import GoldRulesSaved, GoldRulesShown, GoldRulesUnchanged, gold_rules_of, set_gold_rules
from core.steps.match_conflicts import ConflictDecided, ConflictsListed, conflicts_list, decide_conflict
from core.steps.masters_page import SecuritiesListed, SecurityShown, securities_list, security_detail
from ports.identity.base import User

router = APIRouter(prefix="/api/amaze/masters", tags=["masters"], dependencies=[Depends(backend_user)])
DbSession = Annotated[Session, Depends(get_db_session)]


@router.get("/securities", response_model=SecuritiesListed)
def list_securities(session: DbSession, q: str | None = None, disagree: bool = False):
    return read(session, lambda: securities_list(session, q=q, disagree=disagree))  # 7.37c: providers disagree


@router.get("/securities/{internal_id}", response_model=SecurityShown)
def show_security(internal_id: str, session: DbSession):
    return read(session, lambda: security_detail(session, internal_id))


class DecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    decision: Literal["same_as", "new_security"]
    internal_id: str | None = None


@router.get("/conflicts", response_model=ConflictsListed)
def list_conflicts(session: DbSession, status: Literal["open", "decided"] | None = None):
    return read(session, lambda: conflicts_list(session, status=status))


@router.post("/conflicts/{conflict_id}/decision", response_model=ConflictDecided)
def decide(conflict_id: UUID, body: DecisionInput, session: DbSession, user: Annotated[User, Depends(backend_team_user)]):
    return in_transaction(session, lambda: decide_conflict(session, conflict_id=conflict_id, decision=body.decision,
                                                           internal_id=body.internal_id, user=user))


class GoldRulesInput(BaseModel):
    """Phase 7.37c: the whole hierarchy a person saves; providers and elements are checked by the step (typed refusals)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    default_order: list[str] = Field(min_length=1)
    overrides: dict[str, Annotated[list[str], Field(min_length=1)]] = {}


@router.get("/gold-rules", response_model=GoldRulesShown)
def show_gold_rules(session: DbSession):
    return read(session, lambda: gold_rules_of(session))


@router.post("/gold-rules", response_model=GoldRulesSaved | GoldRulesUnchanged)
def save_gold_rules(body: GoldRulesInput, session: DbSession, user: Annotated[User, Depends(backend_team_user)]):
    return in_transaction(session, lambda: set_gold_rules(session, default_order=list(body.default_order),
                                                          overrides={k: list(v) for k, v in body.overrides.items()},
                                                          user=user))
