"""Describe a rule in words (phase 7.38; plan docs/plans/phase-7.38.md, sections 5 and 6). Agents propose, people decide, code
writes the SQL.

build_input()     read only: the RuleBuilderAgent's input. The feed is registered and mapped; the caller is a data steward (the
                  agent's approver role). Only the feed's own mapped elements are sent, never glossary candidates; sample values
                  only when SEND_SAMPLE_VALUES is true. Who asked and the feed's id stay out of what the model is sent.
record_build()    the model call (the caller reads, ends that transaction, then calls this): the feed row is locked and its
                  mappings checked again in before_write, then the call's log row and the one rule_spec proposal are written.
compile_for_feed() read only, no model: a spec compiled against the feed's mapped elements and the references it is offered.
preview_plan(), run_preview(), record_preview()
                  "Preview affected rows": compile and read (then the transaction ends), run the SQL in the sandbox on the
                  feed's latest fetched file with no session (7.20's draft_rows()), then write one rule_previews row.
preview_page_plan() read only: another page of a preview, the same SQL on the same file (no write).
abandon()         the asker rejects the pending rule_spec (note `abandoned`).
check_preview()   read only: the SQL a spec compiles to, if its latest preview is the caller's, has that SQL and ran on the
                  feed's current latest file; else PreviewRequired. Called before the back-test and again under the lock.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from sqlalchemy.orm import Session

from core.domain.proposal import Proposal
from core.domain.rule_spec import (MAX_RULE_ELEMENTS, ElementBrief, RuleBuilderInput, RuleColumn, RuleSpec,
                                   RuleSpecRefusal)
from core.domain.rules import RuleReference
from core.engine.references import ReferenceNotReleased
from core.engine.rule_compile import CompiledRule, compile_rule
from core.repositories.configuration import MappingRepository
from core.repositories.errors import (ConfigurationChangedMeanwhile, FeedNotRegistered, ManualItemRefused, NotAnApprover,
                                      NothingToMap, NotYourRuleSpec, PreviewRequired, ProposalAlreadyDecided,
                                      ProposalNotFound)
from core.repositories.feed_profiles import FeedProfileRepository
from core.repositories.feeds import FeedRepository
from core.repositories.glossary import GlossaryRepository
from core.repositories.proposals import ProposalRepository
from core.repositories.rule_previews import RulePreviewRepository, sha256_text
from core.repositories.source_fetches import SourceFetchRepository
from core.steps.errors import StepInputError
from core.steps.result import StepResult
from core.steps.rule_references import reference_options
from core.steps.rule_rows import DraftPlan, NoFile, RowsShown, RuleInfo, RuleNotFound, SqlRefused, draft_plan, draft_rows
from core.steps.s1_scope import RunsAgent
from ports.config import Settings
from ports.identity.base import User
from ports.storage.base import BlobNotFound, BlobStore

REQUEST_LENGTH = 500
ASKER_ROLE = "data_steward"  # the RuleBuilderAgent's approver role (plan, assumption A4)


class RuleSpecBuilt(StepResult):
    outcome: Literal["rule_spec_built"] = "rule_spec_built"
    proposal_id: UUID
    log_id: UUID
    spec: RuleSpec
    rule_key: str
    description: str
    notes: list[str]


class RuleCompiled(StepResult):
    """The SQL code wrote for a spec, exactly as it would be stored and run."""

    outcome: Literal["rule_compiled"] = "rule_compiled"
    sql: str
    element_keys: list[str]
    references: list[RuleReference]


def _mapped(session: Session, feed_id: UUID):
    feed = FeedRepository(session).get(feed_id)
    if feed.stage != "registered":
        raise FeedNotRegistered(f"Feed {feed.code!r} is {feed.stage}; only a registered feed has rules")
    mappings = MappingRepository(session).current_for_feed(feed_id)
    if not mappings:
        raise NothingToMap(f"Feed {feed.code!r} has no current mapping to write a rule for")
    return feed, mappings


def feed_columns(session: Session, feed_id: UUID) -> list[RuleColumn]:
    """Read only: the columns of `curated` a rule of this feed reads (its current mappings), in mapping order."""
    glossary = GlossaryRepository(session)
    return [RuleColumn(key=m.element_key, data_type=glossary.get_current(m.element_key).data_type)
            for m in MappingRepository(session).current_for_feed(feed_id)]


def compile_for_feed(session: Session, *, feed_id: UUID, spec: RuleSpec) -> RuleCompiled | RuleSpecRefusal:
    compiled = compile_rule(spec, feed_columns(session, feed_id), reference_options(session, feed_id))
    if not isinstance(compiled, CompiledRule):
        return compiled
    return RuleCompiled(sql=compiled.sql, element_keys=compiled.element_keys, references=compiled.references)


def _profile_samples(session: Session, feed_id: UUID) -> dict[str, list[str]]:
    """The latest profile's sample values (at most 5 per column), by file column."""
    profile = FeedProfileRepository(session).latest(feed_id)
    return {c.name: list(c.samples)[:5] for c in profile.columns} if profile else {}


def build_input(session: Session, *, feed_id: UUID, user: User, request: str, settings: Settings) -> RuleBuilderInput:
    """Read only. StepInputError (the words), NotAnApprover, FeedNotRegistered, NothingToMap."""
    request = " ".join(request.split())
    if not request or len(request) > REQUEST_LENGTH:
        raise StepInputError(f"Describe the rule in 1 to {REQUEST_LENGTH} characters")
    if ASKER_ROLE not in user.roles:
        raise NotAnApprover(f"A rule built from words is decided by the {ASKER_ROLE} who asked; {user.id} has {user.roles}")
    feed, mappings = _mapped(session, feed_id)
    glossary = GlossaryRepository(session)
    samples = _profile_samples(session, feed_id) if settings.send_sample_values else {}
    elements = []
    for m in mappings[:MAX_RULE_ELEMENTS]:
        e = glossary.get_current(m.element_key)
        elements.append(ElementBrief(key=e.key, name=e.name, definition=e.definition, data_type=e.data_type,
                                     unit=getattr(e, "unit", None) or None,
                                     values=samples.get(m.source_field, []) if e.data_type == "string" else []))
    return RuleBuilderInput(request=request, feed_code=feed.code, feed_name=feed.name, elements=elements,
                            references=reference_options(session, feed_id), asked_by=user.id, feed_id=feed.id,
                            mapping_ids=sorted(m.id for m in mappings),
                            elements_cut=max(0, len(mappings) - MAX_RULE_ELEMENTS))


def record_build(session: Session, *, agent: RunsAgent, agent_input: RuleBuilderInput,
                 lock_first: Callable[[Session], object] | None = None) -> RuleSpecBuilt:
    """`lock_first`: the caller's own lock, taken first in before_write (an onboarding: lock_onboarding(), 7.36e)."""
    def still_as_input(s: Session) -> None:
        if lock_first is not None:
            lock_first(s)
        feed = FeedRepository(s).lock(agent_input.feed_id)
        if feed.stage != "registered":
            raise FeedNotRegistered(f"Feed {feed.code!r} became {feed.stage} while the agent answered")
        if sorted(m.id for m in MappingRepository(s).current_for_feed(feed.id)) != agent_input.mapping_ids:
            raise ConfigurationChangedMeanwhile(f"The mappings of feed {feed.code!r} changed while the agent answered")

    run = agent.run(session, agent_input, before_write=still_as_input)
    if len(run.proposals) != 1 or run.proposals[0].kind != "rule_spec":
        raise ValueError("The rule builder expects exactly one rule_spec proposal from the agent")
    proposal = run.proposals[0]
    payload = proposal.payload
    return RuleSpecBuilt(proposal_id=proposal.id, log_id=run.log_id, spec=RuleSpec.model_validate(payload["spec"]),
                         rule_key=payload["rule_key"], description=payload["description"], notes=list(payload["notes"]))


# ---------------------------------------------------------------- the asker's own pending spec


def own_spec(session: Session, *, feed_id: UUID, proposal_id: UUID, user: User, lock: bool = False) -> Proposal:
    """The pending rule_spec proposal of this feed that `user` asked for. ProposalNotFound (none of this feed),
    NotYourRuleSpec (another person's), ProposalAlreadyDecided (added or abandoned)."""
    proposals = ProposalRepository(session)
    proposal = proposals.lock(proposal_id) if lock else proposals.get(proposal_id)
    if proposal.kind != "rule_spec" or proposal.payload.get("feed_id") != str(feed_id):
        raise ProposalNotFound(f"Proposal {proposal_id} is not a rule built from words for this feed")
    if proposal.payload.get("asked_by") != user.id:
        raise NotYourRuleSpec(f"only {proposal.payload.get('asked_by')}, who asked, decides this rule")
    if proposal.status != "pending":
        raise ProposalAlreadyDecided(f"The rule built from words is already {proposal.status}")
    return proposal


class RuleSpecAbandoned(StepResult):
    outcome: Literal["rule_spec_abandoned"] = "rule_spec_abandoned"
    proposal_id: UUID


def abandon(session: Session, *, feed_id: UUID, proposal_id: UUID, user: User) -> RuleSpecAbandoned:
    own_spec(session, feed_id=feed_id, proposal_id=proposal_id, user=user, lock=True)
    ProposalRepository(session).record_decision(proposal_id, user=user, decision="rejected", note="abandoned")
    return RuleSpecAbandoned(proposal_id=proposal_id)


# ---------------------------------------------------------------- Preview affected rows


class RulePreviewed(StepResult):
    outcome: Literal["rule_previewed"] = "rule_previewed"
    preview_id: UUID
    sql: str  # the SQL that ran, exactly as Add item stores it
    rows: RowsShown


PreviewAnswer = RulePreviewed | RuleSpecRefusal | NoFile | SqlRefused | ReferenceNotReleased


@dataclass(frozen=True)
class PreviewPlan:
    feed_id: UUID
    proposal_id: UUID
    user_id: str
    spec: dict[str, Any]
    sql: str
    fetch_id: UUID
    draft: DraftPlan


def _rule(proposal: Proposal, compiled: RuleCompiled) -> RuleInfo:
    return RuleInfo(rule_key=proposal.payload.get("rule_key") or "described_rule",
                    description=proposal.payload.get("description") or "A rule built from words.", sql=compiled.sql,
                    element_keys=compiled.element_keys, references=compiled.references)


def preview_plan(session: Session, *, feed_id: UUID, proposal_id: UUID, user: User,
                 spec: RuleSpec) -> PreviewPlan | RuleSpecRefusal | NoFile:
    """Read only."""
    proposal = own_spec(session, feed_id=feed_id, proposal_id=proposal_id, user=user)
    compiled = compile_for_feed(session, feed_id=feed_id, spec=spec)
    if not isinstance(compiled, RuleCompiled):
        return compiled
    fetch = SourceFetchRepository(session).latest_fetched(feed_id)
    if fetch is None or fetch.blob_ref is None:
        return NoFile(reason="The feed has no fetched file yet: there is no file to run the rule on.")
    return PreviewPlan(feed_id=feed_id, proposal_id=proposal_id, user_id=user.id, spec=spec.model_dump(mode="json"),
                       sql=compiled.sql, fetch_id=fetch.id,
                       draft=draft_plan(session, feed_id, _rule(proposal, compiled), file_ref=fetch.blob_ref))


def run_preview(plan: PreviewPlan, *, blob_store: BlobStore, rule_timeout_seconds: float, size: int,
                column: str | None = None) -> tuple[RowsShown | NoFile | SqlRefused | ReferenceNotReleased, str | None]:
    """No session: every flagged row (page 1), and the SHA-256 of the file it ran on."""
    try:
        file_sha256 = hashlib.sha256(blob_store.get(plan.draft.file_ref)).hexdigest()
    except BlobNotFound:
        return NoFile(reason="The feed's latest file is no longer stored."), None
    shown = draft_rows(plan.draft, blob_store=blob_store, rule_timeout_seconds=rule_timeout_seconds, failing_only=True,
                       page=1, size=size, column=column)
    return shown, file_sha256


def record_preview(session: Session, plan: PreviewPlan, shown: RowsShown, file_sha256: str, *, user: User) -> RulePreviewed:
    """The proposal row locked and checked again, then the preview written (the database checks it too)."""
    own_spec(session, feed_id=plan.feed_id, proposal_id=plan.proposal_id, user=user, lock=True)
    preview = RulePreviewRepository(session).add(
        feed_id=plan.feed_id, proposal_id=plan.proposal_id, user_id=plan.user_id, sql=plan.sql, spec=plan.spec,
        fetch_id=plan.fetch_id, file_sha256=file_sha256, rows=shown.counts.rows, flagged=shown.counts.failing)
    return RulePreviewed(preview_id=preview.id, sql=plan.sql, rows=shown)


def preview_page_plan(session: Session, *, feed_id: UUID, preview_id: UUID) -> DraftPlan | RuleNotFound | NoFile:
    """Read only: the stored SQL on the stored file, for another page."""
    preview = RulePreviewRepository(session).get(preview_id)
    if preview is None or preview.feed_id != feed_id:
        return RuleNotFound()
    fetch = next((f for f in SourceFetchRepository(session).list_for_feed(feed_id) if f.id == preview.fetch_id), None)
    if fetch is None or fetch.blob_ref is None:
        return NoFile(reason="The file this preview ran on is no longer known.")
    compiled = compile_for_feed(session, feed_id=feed_id, spec=RuleSpec.model_validate(preview.spec))
    keys, references = (compiled.element_keys, compiled.references) if isinstance(compiled, RuleCompiled) else ([], [])
    rule = _rule(ProposalRepository(session).get(preview.proposal_id),
                 RuleCompiled(sql=preview.sql, element_keys=keys, references=references))  # the stored SQL runs
    return draft_plan(session, feed_id, rule, file_ref=fetch.blob_ref)


# ---------------------------------------------------------------- Add item: only as last previewed


def check_preview(session: Session, *, feed_id: UUID, proposal: Proposal, user: User, spec: RuleSpec) -> RuleCompiled:
    """Read only. ManualItemRefused (the spec does not compile), PreviewRequired (no preview, another person's, other SQL, an
    older file)."""
    compiled = compile_for_feed(session, feed_id=feed_id, spec=spec)
    if not isinstance(compiled, RuleCompiled):
        raise ManualItemRefused(f"The rule cannot be compiled ({compiled.outcome}): fix its chips first")
    latest = RulePreviewRepository(session).latest(proposal.id)
    if latest is None:
        raise PreviewRequired("press Preview affected rows before you add the rule")
    if latest.user_id != user.id:
        raise PreviewRequired("the latest preview of this rule is another person's: preview it yourself")
    if latest.sql_sha256 != sha256_text(compiled.sql):
        raise PreviewRequired("the rule changed since its last preview: preview it again")
    fetch = SourceFetchRepository(session).latest_fetched(feed_id)
    if fetch is None or fetch.id != latest.fetch_id:
        raise PreviewRequired("the feed has a newer file than the one previewed: preview it again")
    return compiled
