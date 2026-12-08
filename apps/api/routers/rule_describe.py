"""Phase 7.38: Add rule -> Describe it, at an onboarding's Rules step (plan docs/plans/phase-7.38.md, section 6). Agents propose,
people decide, code writes the SQL.

POST /api/amaze/onboardings/{id}/rule-specs                       {request}: the RuleBuilderAgent's spec and code's SQL
POST /api/amaze/onboardings/{id}/rule-specs/compile               {spec}: code only (a chip edit), no model call, no write
POST /api/amaze/onboardings/{id}/rule-specs/{proposal_id}/preview {spec, size, column}: every flagged row of the latest
                                                                  file (page 1), and one rule_previews row
GET  /api/amaze/onboardings/{id}/rule-previews/{preview_id}/rows  ?page=&size=&column=: another page; no write
POST /api/amaze/onboardings/{id}/rule-specs/{proposal_id}/abandon the asker rejects the spec
Add item is the onboarding's own POST /{id}/items with {kind: rule, spec, built_from, rule_key, description}.

Every answer is a typed result. The model call follows the repository pattern (read, end the transaction, call, lock and check
again, write); the preview reads, ends the transaction, runs in the sandbox with no session, then writes.
"""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from agents.rule_builder import RuleBuilderAgent
from apps.api.deps import backend_user, get_app_settings, get_blob_store_port, get_db_session, get_rule_builder_agent
from apps.api.transactions import in_transaction, read
from core.domain.rule_spec import (ReferenceNotAllowed, RuleBadOperatorForType, RuleBadSpec, RuleBadValue, RuleColumn,
                                   RuleSpec, RuleUnknownColumn, TypeMismatch)
from core.domain.rules import RuleReference
from core.engine.references import ReferenceNotReleased
from core.engine.rule_compile import COMPARE_OPERATORS, VALUE_OPERATORS
from core.steps.onboarding import describing_feed, lock_onboarding
from core.steps.rule_describe import (PreviewPlan, RuleCompiled, RulePreviewed, RuleSpecAbandoned, abandon, build_input,
                                      compile_for_feed, feed_columns, preview_page_plan, preview_plan, record_build,
                                      record_preview, run_preview)
from core.steps.rule_references import reference_options
from core.steps.rule_rows import DraftPlan, NoFile, RowsShown, RuleNotFound, SqlRefused, draft_rows
from ports.config import Settings
from ports.identity import User
from ports.storage.base import BlobStore

router = APIRouter(prefix="/api/amaze/onboardings", tags=["describe a rule"], dependencies=[Depends(backend_user)])
DbSession = Annotated[Session, Depends(get_db_session)]
Operator = Annotated[User, Depends(backend_user)]
AppSettings = Annotated[Settings, Depends(get_app_settings)]
Blobs = Annotated[BlobStore, Depends(get_blob_store_port)]
Builder = Annotated[RuleBuilderAgent, Depends(get_rule_builder_agent)]

Compiled = Annotated[RuleCompiled | RuleUnknownColumn | RuleBadOperatorForType | RuleBadValue | TypeMismatch | RuleBadSpec
                     | ReferenceNotAllowed, Field(discriminator="outcome")]
Previewed = Annotated[RulePreviewed | RuleUnknownColumn | RuleBadOperatorForType | RuleBadValue | TypeMismatch | RuleBadSpec
                      | ReferenceNotAllowed | NoFile | SqlRefused | ReferenceNotReleased, Field(discriminator="outcome")]
Page = Annotated[RowsShown | RuleNotFound | NoFile | SqlRefused | ReferenceNotReleased, Field(discriminator="outcome")]


class BuildBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request: str


class SpecBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    spec: RuleSpec


class PreviewBody(SpecBody):
    size: Annotated[int, Field(ge=1)] = 50
    column: str | None = None  # the column whose failing values are counted (default: the rule's first)


class Built(BaseModel):
    outcome: Literal["rule_spec_built"] = "rule_spec_built"
    proposal_id: UUID
    log_id: UUID
    spec: RuleSpec
    rule_key: str
    description: str
    notes: list[str]
    query: Compiled  # the SQL code wrote from the spec, or why it cannot yet
    # what the chips may offer: the feed's mapped elements, the other feeds' data it may read, the operators by type
    columns: list[RuleColumn]
    references: list[RuleReference]
    operators: dict[str, list[str]]
    comparisons: dict[str, list[str]]


@router.post("/{session_id}/rule-specs", response_model=Built,
             responses={403: {"description": "not a data steward"}, 409: {"description": "not the Rules step"}})
def build(session_id: UUID, body: BuildBody, session: DbSession, user: Operator, settings: AppSettings,
          agent: Builder) -> Built:
    feed_id = read(session, lambda: describing_feed(session, session_id))
    agent_input = read(session, lambda: build_input(session, feed_id=feed_id, user=user, request=body.request,
                                                    settings=settings))  # the transaction ends before the model call
    built = in_transaction(session, lambda: record_build(session, agent=agent, agent_input=agent_input,
                                                         lock_first=lambda s: lock_onboarding(s, session_id)))
    query, columns, references = read(session, lambda: (compile_for_feed(session, feed_id=feed_id, spec=built.spec),
                                                        feed_columns(session, feed_id), reference_options(session, feed_id)))
    return Built(**built.model_dump(exclude={"outcome"}), query=query, columns=columns, references=references,
                 operators={t: list(ops) for t, ops in VALUE_OPERATORS.items()},
                 comparisons={t: list(ops) for t, ops in COMPARE_OPERATORS.items()})


@router.post("/{session_id}/rule-specs/compile", response_model=Compiled)
def compile_spec(session_id: UUID, body: SpecBody, session: DbSession) -> Compiled:
    return read(session, lambda: compile_for_feed(session, feed_id=describing_feed(session, session_id), spec=body.spec))


@router.post("/{session_id}/rule-specs/{proposal_id}/preview", response_model=Previewed,
             responses={403: {"description": "not_your_rule_spec"}, 409: {"description": "the spec was decided"}})
def preview(session_id: UUID, proposal_id: UUID, body: PreviewBody, session: DbSession, user: Operator,
            settings: AppSettings, blobs: Blobs) -> Previewed:
    plan = read(session, lambda: preview_plan(session, feed_id=describing_feed(session, session_id),
                                              proposal_id=proposal_id, user=user, spec=body.spec))
    if not isinstance(plan, PreviewPlan):
        return plan
    shown, file_sha256 = run_preview(plan, blob_store=blobs, rule_timeout_seconds=settings.rule_timeout_seconds,
                                     size=min(body.size, settings.rule_rows_max_size), column=body.column)
    if not isinstance(shown, RowsShown):
        return shown
    return in_transaction(session, lambda: _in_onboarding(
        session, session_id, lambda _feed: record_preview(session, plan, shown, file_sha256, user=user)))


@router.get("/{session_id}/rule-previews/{preview_id}/rows", response_model=Page)
def preview_rows(session_id: UUID, preview_id: UUID, session: DbSession, settings: AppSettings, blobs: Blobs,
                 page: Annotated[int, Query(ge=1)] = 1, size: Annotated[int, Query(ge=1)] = 50,
                 column: str | None = None) -> Page:
    plan = read(session, lambda: preview_page_plan(session, feed_id=describing_feed(session, session_id),
                                                   preview_id=preview_id))  # the transaction ends here
    if not isinstance(plan, DraftPlan):
        return plan
    return draft_rows(plan, blob_store=blobs, rule_timeout_seconds=settings.rule_timeout_seconds, failing_only=True,
                      page=page, size=min(size, settings.rule_rows_max_size), column=column)


@router.post("/{session_id}/rule-specs/{proposal_id}/abandon", response_model=RuleSpecAbandoned,
             responses={403: {"description": "not_your_rule_spec"}, 409: {"description": "already added or abandoned"}})
def abandon_spec(session_id: UUID, proposal_id: UUID, session: DbSession, user: Operator) -> RuleSpecAbandoned:
    """Allowed on any step: a spec left pending when the person moved on can still be abandoned."""
    return in_transaction(session, lambda: _in_onboarding(
        session, session_id, lambda feed_id: abandon(session, feed_id=feed_id, proposal_id=proposal_id, user=user)))


def _in_onboarding(session: Session, session_id: UUID, work):
    """7.36d/e: a write of an onboarding starts with lock_onboarding() (source lock, feed row, onboarding row; a rejected
    onboarding is refused, 409 onboarding_rejected); the step then locks the rule_spec row."""
    return work(lock_onboarding(session, session_id).feed_id)
