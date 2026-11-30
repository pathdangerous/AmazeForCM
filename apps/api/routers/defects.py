"""Phase 7.25: the defect repository (plan docs/plans/phase-7.25.md). Any backend role may act (assumption 8).

POST /api/amaze/defects                  raise a defect on a source (T2)
POST /api/amaze/defects/draft            the DefectDrafterAgent drafts the title and description; it raises nothing (T3)
POST /api/amaze/defects/{id}/assign      assign it (an open defect also moves to assigned)
POST /api/amaze/defects/{id}/status      move it along the lifecycle, end it, or name its duplicate
POST /api/amaze/defects/{id}/comment     add a comment (any state)
POST /api/amaze/defects/{id}/severity    change the severity (an open defect)
POST /api/amaze/defects/{id}/reopen      fixed, verified or closed back to open

The reads are apps/api/routers/defect_suggestions.py (T4) and defect_pages.py (T5). Every answer is a typed outcome in a 200 body
(never a bare error); a malformed body is 422, a blank title or note 422 too.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from agents.defect_drafter import DefectDrafterAgent
from apps.api.deps import (
    backend_user,
    get_app_settings,
    get_db_session,
    get_defect_drafter_agent,
    get_identity_port,
    get_request_notifier,
)
from apps.api.transactions import in_transaction, read
from core.domain.defect import DefectSeverity, SourceKind
from core.steps.defect_draft import DraftResult, defect_draft_input, draft_defect
from core.steps.defects import (
    ChangeResult,
    RaiseResult,
    SourceNotFound,
    assign_defect,
    comment_defect,
    move_defect,
    raise_defect,
    reopen_defect,
    set_defect_severity,
)
from ports.config import Settings
from ports.identity.base import Identity, User
from ports.notify.base import Notifier

router = APIRouter(prefix="/api/amaze", tags=["defects"])
DbSession = Annotated[Session, Depends(get_db_session)]
Person = Annotated[User, Depends(backend_user)]
AppSettings = Annotated[Settings, Depends(get_app_settings)]
RequestNotifier = Annotated[Notifier, Depends(get_request_notifier)]
People = Annotated[Identity, Depends(get_identity_port)]
DrafterAgent = Annotated[DefectDrafterAgent, Depends(get_defect_drafter_agent)]


class RaiseBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_kind: SourceKind
    source_ref: str | None = None  # None for a manual defect
    title: str
    description: str = ""
    severity: DefectSeverity | None = None  # None: the default from the 7.23 impact
    feed: str | None = None  # manual only: a feed id or code
    rule_key: str | None = None  # manual only
    element_key: str | None = None  # manual only


@router.post("/defects", response_model=RaiseResult)
def raise_a_defect(body: RaiseBody, session: DbSession, user: Person, notifier: RequestNotifier,
                   settings: AppSettings) -> RaiseResult:
    return in_transaction(session, lambda: raise_defect(
        session, user=user, source_kind=body.source_kind, source_ref=body.source_ref, title=body.title,
        description=body.description, severity=body.severity, feed=body.feed, rule_key=body.rule_key,
        element_key=body.element_key, notifier=notifier, settings=settings))


class DraftBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_kind: SourceKind
    source_ref: str


@router.post("/defects/draft", response_model=DraftResult)
def draft(body: DraftBody, session: DbSession, user: Person, agent: DrafterAgent, settings: AppSettings) -> DraftResult:
    """T3: the DefectDrafterAgent drafts the title and description from the evidence. Read, end the transaction, call the model
    (logged, no connection held), answer. It writes no defect: the person edits the words and presses Raise."""
    prepared = read(session, lambda: defect_draft_input(session, source_kind=body.source_kind, source_ref=body.source_ref,
                                                        settings=settings))
    if isinstance(prepared, SourceNotFound):
        return prepared
    return draft_defect(session, agent=agent, agent_input=prepared)


class AssignBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assignee: str


@router.post("/defects/{defect_id}/assign", response_model=ChangeResult)
def assign(defect_id: UUID, body: AssignBody, session: DbSession, user: Person, notifier: RequestNotifier,
           people: People) -> ChangeResult:
    return in_transaction(session, lambda: assign_defect(
        session, user=user, defect_id=defect_id, assignee=body.assignee, lookup=people.get_user, notifier=notifier))


class StatusBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to: str
    note: str | None = None
    duplicate_of: str | None = None  # a number (DEF-0007) or an id


@router.post("/defects/{defect_id}/status", response_model=ChangeResult)
def move(defect_id: UUID, body: StatusBody, session: DbSession, user: Person, notifier: RequestNotifier) -> ChangeResult:
    return in_transaction(session, lambda: move_defect(
        session, user=user, defect_id=defect_id, to=body.to, note=body.note, duplicate_of=body.duplicate_of,
        notifier=notifier))


class CommentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str


@router.post("/defects/{defect_id}/comment", response_model=ChangeResult)
def comment(defect_id: UUID, body: CommentBody, session: DbSession, user: Person) -> ChangeResult:
    return in_transaction(session, lambda: comment_defect(session, user=user, defect_id=defect_id, note=body.note))


class SeverityBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    severity: DefectSeverity
    note: str | None = None


@router.post("/defects/{defect_id}/severity", response_model=ChangeResult)
def severity(defect_id: UUID, body: SeverityBody, session: DbSession, user: Person) -> ChangeResult:
    return in_transaction(session, lambda: set_defect_severity(
        session, user=user, defect_id=defect_id, severity=body.severity, note=body.note))


@router.post("/defects/{defect_id}/reopen", response_model=ChangeResult)
def reopen(defect_id: UUID, session: DbSession, user: Person, notifier: RequestNotifier) -> ChangeResult:
    return in_transaction(session, lambda: reopen_defect(session, user=user, defect_id=defect_id, notifier=notifier))
