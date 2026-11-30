"""Drafting a defect's words (phase 7.25, T3; plan docs/plans/phase-7.25.md, assumption 14).

defect_draft_input()   read only: the evidence of a source (core/steps/defect_sources.py), as the DefectDrafterAgent sees it. Sample rows
                       go to the model only when SEND_SAMPLE_VALUES is true, as for the ExceptionFixAgent. A source the tables no longer
                       hold, and a manual defect (it has no evidence), are `source_not_found` with the reason.
draft_defect()         runs the agent (Agent.run(): logged, one call row, no proposal) and returns its two texts.

The agent drafts words and nothing else: this module writes no defect, no event and no proposal. A person edits the text and presses
Raise (core/steps/defects.py). The caller ends its read transaction before draft_defect() (no connection is held during the call).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field
from sqlalchemy.orm import Session

from core.domain.defect_draft import DefectDraftInput
from core.repositories.feeds import FeedRepository
from core.steps.defect_sources import SourceMissing, evidence_of
from core.steps.defects import SourceNotFound
from core.steps.result import StepResult
from core.steps.s1_scope import RunsAgent
from ports.config import Settings


class DraftReady(StepResult):
    outcome: Literal["draft_ready"] = "draft_ready"
    title: str
    description: str
    log_id: UUID  # the logged call that wrote it (rule 4)


DraftResult = Annotated[DraftReady | SourceNotFound, Field(discriminator="outcome")]


def defect_draft_input(session: Session, *, source_kind: str, source_ref: str, settings: Settings,
                       now: datetime | None = None) -> DefectDraftInput | SourceNotFound:
    if source_kind == "manual":
        return SourceNotFound(reason="A manual defect has no evidence to draft from: write it yourself.")
    found = evidence_of(session, source_kind, source_ref, settings=settings, now=now or datetime.now(UTC))
    if isinstance(found, SourceMissing):
        return SourceNotFound(reason=found.reason)
    feed = FeedRepository(session).get(found.feed_id) if found.feed_id else None
    evidence = dict(found.data)
    if not settings.send_sample_values:
        evidence.pop("samples", None)
    return DefectDraftInput(source_kind=found.source_kind, feed_code=feed.code if feed else None, rule_key=found.rule_key,
                            element_key=found.element_key, evidence=evidence)


def draft_defect(session: Session, *, agent: RunsAgent, agent_input: DefectDraftInput) -> DraftReady:
    run = agent.run(session, agent_input)
    return DraftReady(title=run.output.title, description=run.output.description, log_id=run.log_id)
