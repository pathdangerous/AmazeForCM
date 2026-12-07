"""What the backend team sees about one feed (phase 4 plan, sections 9 and 10). Read only.

The source and its conditions; each requirement that selects the feed now, with the conditions its
requester accepted (note 4: where access is restricted knowingly); the latest file; the latest profile
with its undeclared and missing columns, and the history; the ProfilerAgent's summary; the sign-offs; the
registration; and the next action.

Phase 5 (plan, sections 9 and 10): the feed's latest glossary run, and for a registered feed one row per
column of its latest profile (mapping_table). configuration_proposals() lists the glossary_element and
mapping proposals for the Glossary and Feed views.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from core.clock import utc_today
from core.domain.configuration import Mapping
from core.domain.defect import OPEN_STATUSES
from core.domain.feed import Feed, FeedRegistration
from core.domain.go_live import GoLive
from core.domain.load import Load, LoadCertification, LoadStage
from core.domain.mapping import GlossaryRun
from core.domain.product import Product
from core.domain.profiling import FeedProfile, FeedSignoff, ProfileIssue
from core.domain.proposal import Approval
from core.domain.transformation import Transformation
from core.domain.sourcing import SourceFetch, SourceSummary
from core.repositories.certifications import LoadCertificationRepository
from core.repositories.configuration import MappingRepository, RuleRepository
from core.repositories.defects import DefectRepository
from core.repositories.feed_profiles import FeedProfileRepository
from core.repositories.feed_registrations import FeedRegistrationRepository
from core.repositories.feed_signoffs import FeedSignoffRepository
from core.repositories.errors import FeedNotFound
from core.repositories.feeds import FeedRepository
from core.repositories.file_patterns import FilePatternRepository
from core.repositories.glossary import GlossaryRepository
from core.repositories.glossary_runs import GlossaryRunRepository
from core.repositories.go_lives import GoLiveRepository
from core.repositories.loads import LoadRepository
from core.repositories.products import ProductRepository
from core.repositories.proposals import ProposalRepository
from core.repositories.requirements import RequirementRepository
from core.repositories.rule_errors import RuleError, RuleErrorRepository
from core.repositories.source_choices import SourceChoiceRepository
from core.repositories.source_fetches import SourceFetchRepository
from core.repositories.transformations import TransformationRepository
from core.steps.candidates import candidate_list, covered_by, new_columns
from core.steps.cannot_map import ColumnsNotLoaded, columns_not_loaded
from core.steps.exceptions import all_groups
from core.domain.schedule import FeedSchedule
from core.repositories.schedules import FeedScheduleRepository
from core.steps.profile_erase import ProfileErasure, erasures_of, keep_reasons
from core.steps.s02_profile import ProfileSummary, _key_part, summary_of, todo_actions
from core.steps.s10_transform import EffectiveKeyPolicy, effective_key_policy
from ports.connectors.catalogue import SourceCatalogue, SourceConditions, UnknownSource
from ports.connectors.dropzone import DropzoneConnector

FeedAction = Literal["profile", "summarise", "sign_off", "register"]
CONFIGURATION_KINDS = ("glossary_element", "mapping")


class FeedRequirement(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    title: str
    status: str
    requester_id: str
    raised_at: datetime  # phase 7.5, P7: the requirement's created_at, to tell same-title requirements apart
    basis: str | None
    accepted_conditions: SourceConditions | None  # None for a known source: Amaze holds the agreement


class ProfileOnPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    version: int
    outcome: str
    at: datetime
    id: UUID | None = None  # phase 7.16
    keep_reason: str | None = None  # phase 7.16: why the profile may not be erased now (None: it may)


WhyNone = Literal["with_glossary_builder", "rejected_by_glossary_owner", "type_does_not_fit"]


class PendingMapping(BaseModel):
    model_config = ConfigDict(frozen=True)

    proposal_id: UUID
    candidates: list[str]
    recommended: str | None  # None: a tie, the steward must choose
    reason: str
    # phase 7.28b: who asked. `manual` is a person's request for a glossary element (requested_by is that person); `agent` is the
    # MappingAgent's own proposal (nobody asked).
    origin: str = "agent"
    requested_by: str | None = None


class ColumnMapping(BaseModel):
    """One column of a registered feed's latest profile, as the Mapping table shows it (phase 5 plan, section 10)."""

    model_config = ConfigDict(frozen=True)

    name: str
    type: str | None
    source_says: str | None  # the field the spec declares for this column
    mapped_to: str | None
    mapped_version: int | None
    pending: PendingMapping | None
    why_none: WhyNone | None  # only when neither mapped nor pending; None: nothing proposed yet
    versions: list[Mapping]


class ProposalOnPage(BaseModel):
    """A glossary_element or mapping proposal as the Glossary and Feed views show it."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    kind: str
    status: str
    created_at: datetime
    decided_at: datetime | None
    feed_id: UUID
    feed_code: str
    feed_name: str
    feed_deleted: bool = False  # the feed was hard-deleted (7.9); code and name come from feed_deletions
    column: str
    payload: dict[str, Any]  # the options (glossary) or the candidates (mapping)
    reason: str  # the agent's
    required_approver_roles: list[str]
    decisions: list[Approval]


class TransformationsOnPage(BaseModel):
    """Phase 7.8, task 4.3: the approved transformations (the highest version per mapped column), the transformation
    proposals waiting for the data steward (newest first) and what a load does with duplicated keys now."""

    model_config = ConfigDict(frozen=True)

    current: list[Transformation]
    pending: list[ProposalOnPage]
    key_policy: EffectiveKeyPolicy


class PendingGlossary(BaseModel):
    """Phase 7.28b: a glossary proposal of this feed that waits for a decision, with the roles of its steps and who decided so far
    (the glossary owner decides it on the Glossary page; the feed page only says that it waits)."""

    model_config = ConfigDict(frozen=True)

    proposal_id: UUID
    column: str
    required_approver_roles: list[str]
    decisions: list[Approval]


class ExceptionWait(BaseModel):
    """Phase 7.28b: `groups` exception groups, across every held scheduled load of the feed, wait for `role`. An open group (or
    one whose fix was rejected) waits for the exception manager; a fix waits for the role of its next step. `person` is the one
    who may take a data owner's step (the feed's registered owner); `decided_by` who decided the earlier steps of those fixes."""

    model_config = ConfigDict(frozen=True)

    role: str
    person: str | None
    decided_by: list[str]
    groups: int


class StoredFileCheck(BaseModel):
    """What stored_file_waiting() needs, read from the database first so the folder can be listed with no connection held."""

    model_config = ConfigDict(frozen=True)

    source_ref: str
    since: datetime | None  # when the feed was last fetched, any outcome; None: never
    upload_only: bool  # the one fetch the feed has is the upload's own: the folder's one file is the upload's copy of it
    pattern: str | None = None  # phase 7.35: the feed's file-name pattern in force; only matching files count


class TodoAction(BaseModel):
    """T1: a profile action a person selected and said they would carry out themselves ("I'll do it")."""

    model_config = ConfigDict(frozen=True)

    proposal_id: UUID
    action: str
    columns: list[str]
    reason: str


class FeedPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    feed: Feed
    source: SourceSummary | None
    requirements: list[FeedRequirement]
    last_file: SourceFetch | None
    profile: FeedProfile | None  # the latest
    not_loaded: ColumnsNotLoaded  # 7.22: the columns the loads leave out, by name: ignored, and waiting for glossary
    undeclared_columns: list[str]  # in the file, not declared by the spec
    missing_columns: list[str]  # declared by the spec, not in the file
    profiles: list[ProfileOnPage]
    summary: ProfileSummary | None  # of the latest profile
    summary_status: str | None
    signoffs: list[FeedSignoff]
    registration: FeedRegistration | None
    next_action: FeedAction | None
    glossary_run: GlossaryRun | None  # phase 5: the latest
    columns: list[ColumnMapping]  # phase 5: a registered feed's mapping table; empty before registration
    rules: RulesOnPage  # phase 6
    go_live: GoLiveOnPage
    loads: list[LoadOnPage]  # the latest LOADS_ON_PAGE, newest first
    product: Product | None = None  # phase 7: the product made at the feed's first release
    parked_columns: list[str] = []  # phase 7: step 12's new columns, not mapped yet
    # phase 7.5, P11: the title of every requirement in the latest profile's coverage, selecting the feed or not
    coverage_titles: dict[UUID, str] = {}
    # phase 7.8, task 3.1: what code found in the latest profile's file (read only; the UI shows it later)
    issues: list[ProfileIssue] = []
    # phase 7.8, task 4.3: step 10 (set by feed_page(); the default keeps a hand-built page valid)
    transformations: TransformationsOnPage | None = None
    todo_actions: list[TodoAction] = []  # phase 7.12, T1: the manual profile actions still to be done by a person
    erasures: list[ProfileErasure] = []  # phase 7.16: the erases of profiling history, oldest first
    schedule: FeedSchedule | None = None  # phase 7.21: the version in force; None is "Schedule not set"
    schedules: list[FeedSchedule] = []  # every version, oldest first
    # phase 7.28b: the facts behind the feed page's "!" marks. All read only; no model call.
    pending_glossary: list[PendingGlossary] = []
    stored_file_waiting: bool = False  # set by the API after the page is read (a file in the drop folder newer than the last fetch)
    exception_waits: list[ExceptionWait] = []
    pending_holds: list[str] = []  # 7.30: columns on hold, a decision still to make
    open_defects_by_assignee: dict[str, int] = {}


class RuleOnPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    rule_key: str
    version: int
    description: str
    sql: str
    proposal_id: UUID
    created_at: datetime
    backtest: dict[str, Any] | None  # of the proposal the rule came from


class RulesOnPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    current: list[RuleOnPage]
    pending: list[ProposalOnPage]  # rule proposals waiting for the steward or the checker, newest first
    rejected_keys: list[str]  # not proposed again


class GoLiveOnPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    latest: GoLive | None
    hypercare_active: bool
    pending_summary: ProposalOnPage | None  # the review_summary waiting for the feed's owner


class LoadOnPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    purpose: str
    status: str
    received_at: datetime
    finished_at: datetime | None
    failed_stage: str | None
    failure: str | None
    go_live_id: UUID | None
    stages: list[LoadStage]
    # Phase 7: step 12's arrival and step 15's certification (None for a go-live test load, and before they ran)
    arrival_outcome: str | None = None
    arrival_detail: dict[str, Any] | None = None
    certification: LoadCertification | None = None
    rerun_of_load_id: UUID | None = None  # phase 7.14: a rerun of this held load's file, and why
    rerun_reason: str | None = None
    rule_errors: list[RuleError] = []  # phase 7.33b: the rules that raised or timed out (the load is held)
    as_of_date: date | None = None  # phase 7.35: the date in the file name its fetch took by the feed's pattern


LOADS_ON_PAGE = 10


def load_on_page(session: Session, load: Load) -> LoadOnPage:
    return LoadOnPage(id=load.id, purpose=load.purpose, status=load.status, received_at=load.received_at,
                      finished_at=load.finished_at, failed_stage=load.failed_stage, failure=load.failure,
                      go_live_id=load.go_live_id, stages=LoadRepository(session).stages(load.id),
                      arrival_outcome=load.arrival_outcome, arrival_detail=load.arrival_detail,
                      certification=LoadCertificationRepository(session).for_load(load.id),
                      rerun_of_load_id=load.rerun_of_load_id, rerun_reason=load.rerun_reason,
                      rule_errors=RuleErrorRepository(session).for_load(load.id),
                      as_of_date=SourceFetchRepository(session).as_of_date(load.fetch_id) if load.fetch_id else None)


def parked_columns(session: Session, feed_id: UUID) -> list[str]:
    """Columns step 12 found in a delivery that the feed did not have, which no current mapping names yet (they
    wait for the glossary builder, the mapping step and a new go-live)."""
    profiles = FeedProfileRepository(session).history(feed_id)
    mapped = {m.source_field for m in MappingRepository(session).current_for_feed(feed_id)}
    seen: set[str] = set()
    parked: list[str] = []
    for profile in profiles:
        names = [c.name for c in profile.columns]
        if profile.profiled_by == "step_12":
            parked += [n for n in names if n not in seen and n not in mapped and n not in parked]
        seen |= set(names)
    return parked


def _rules_on_page(session: Session, feed: Feed) -> RulesOnPage:
    proposals, rules = ProposalRepository(session), RuleRepository(session)
    current = [RuleOnPage(id=r.id, rule_key=r.rule_key, version=r.version, description=r.description, sql=r.sql,
                          proposal_id=r.proposal_id, created_at=r.created_at,
                          backtest=proposals.get(r.proposal_id).payload.get("backtest"))
               for r in rules.current_for_feed(feed.id)]
    pending = sorted(proposals.list_for_feed(feed.id, "rule", status="pending"), key=lambda p: (p.created_at, str(p.id)),
                     reverse=True)
    return RulesOnPage(current=current, pending=[proposal_on_page(session, p.id) for p in pending],
                       rejected_keys=sorted(rules.rejected_keys(feed.id)))


def _transformations_on_page(session: Session, feed: Feed) -> TransformationsOnPage:
    pending = sorted(ProposalRepository(session).list_for_feed(feed.id, "transformation", status="pending"),
                     key=lambda p: (p.created_at, str(p.id)), reverse=True)
    return TransformationsOnPage(current=TransformationRepository(session).current_for_feed(feed.id),
                                 pending=[proposal_on_page(session, p.id) for p in pending],
                                 key_policy=effective_key_policy(session, feed.id))


def _go_live_on_page(session: Session, feed: Feed, today: date) -> GoLiveOnPage:
    latest = GoLiveRepository(session).latest(feed.id)
    waiting = ProposalRepository(session).list_for_feed(feed.id, "review_summary", status="pending")
    return GoLiveOnPage(latest=latest, hypercare_active=latest is not None and today <= latest.hypercare_until,
                        pending_summary=proposal_on_page(session, waiting[-1].id) if waiting else None)


def _pending_glossary(session: Session, feed: Feed) -> list[PendingGlossary]:
    proposals = ProposalRepository(session)
    waiting = sorted(proposals.list_for_feed(feed.id, "glossary_element", status="pending"),
                     key=lambda p: (p.created_at, str(p.id)))
    return [PendingGlossary(proposal_id=p.id, column=p.payload.get("source_field", ""),
                            required_approver_roles=p.required_approver_roles, decisions=proposals.approvals(p.id))
            for p in waiting]


def _exception_waits(session: Session, feed: Feed) -> list[ExceptionWait]:
    """What waits on each role in ALL the feed's held scheduled loads, not one: the open groups, and the fixes at the step whose
    role waits. Read only; the groups come from the one function the Exceptions section and the Exception manager read."""
    owner = FeedRegistrationRepository(session).current(feed.id)
    owner_id = owner.owner_id if owner else None
    proposals, tally = ProposalRepository(session), {}
    for load in LoadRepository(session).list_for_feed(feed.id):
        if load.status != "held" or load.purpose != "scheduled":
            continue
        for group in all_groups(session, load.id):
            fix = group.fix
            if group.state == "open":
                key = ("exception_manager", None, ())
            elif fix is not None and fix.status == "pending" and fix.approvals < len(fix.required_approver_roles):
                role = fix.required_approver_roles[fix.approvals]
                key = (role, owner_id if role == "data_owner" else None,
                       tuple(a.decided_by for a in proposals.approvals(fix.proposal_id)))
            else:
                continue
            tally[key] = tally.get(key, 0) + 1
    return [ExceptionWait(role=role, person=person, decided_by=list(decided), groups=n)
            for (role, person, decided), n in sorted(tally.items(), key=lambda kv: (kv[0][0], str(kv[0][1]), kv[0][2]))]


def _open_defects_by_assignee(session: Session, feed: Feed) -> dict[str, int]:
    """The feed's open defects (the statuses the Monitoring counts call open) per person they are assigned to."""
    counts: dict[str, int] = {}
    for defect in DefectRepository(session).list_all():
        if defect.feed_id == feed.id and defect.status in OPEN_STATUSES and defect.assignee:
            counts[defect.assignee] = counts.get(defect.assignee, 0) + 1
    return counts


def stored_file_check(session: Session, feed: Feed) -> StoredFileCheck | None:
    """Read only (database). None for a feed that has no drop folder. The caller ends its transaction, then asks
    stored_file_waiting(): the folder is listed with no database connection held."""
    if feed.connector != "dropzone" or not feed.source_ref:
        return None
    fetches = SourceFetchRepository(session).list_for_feed(feed.id)  # newest first
    pattern = FilePatternRepository(session).current(feed.id)
    return StoredFileCheck(source_ref=feed.source_ref, since=fetches[0].created_at if fetches else None,
                           upload_only=len(fetches) == 1 and fetches[0].outcome == "fetched",
                           pattern=pattern.pattern if pattern is not None else None)


def stored_file_waiting(root: Path, check: StoredFileCheck | None) -> bool:
    """No database. True when the drop folder holds a file written after the feed was last fetched (a re-upload nobody has loaded
    yet). The one file of a feed whose only fetch is the upload's own is that fetch's copy, written just after its row, so it
    does not wait. The folder is read by the drop-folder connector, the one reader of it."""
    if check is None:
        return False
    stored = DropzoneConnector(root).stored(check.source_ref, pattern=check.pattern)
    if stored.newest is None or (check.upload_only and stored.files == 1):
        return False
    return check.since is None or stored.newest > check.since


def _why_none(column, *, last_glossary, with_builder: set[str], glossary) -> WhyNone | None:
    if column.name in with_builder or (last_glossary is not None and last_glossary.status == "pending"):
        return "with_glossary_builder"
    if last_glossary is not None and last_glossary.status == "rejected":
        return "rejected_by_glossary_owner"
    candidates = candidate_list(column.name, column.type, glossary)
    if candidates and not any(c.type_fits for c in candidates):
        return "type_does_not_fit"
    return None


def _asked_by_active_run(session: Session, feed: Feed, mapped: set[str], asked: set[str], glossary) -> set[str]:
    """Phase 7.5, P12 (plan, assumption 15): the columns the feed's active glossary run will ask about, by the
    builder's own rule (s05_glossary.builder_input): the new columns of the run's profile, less those covered_by()
    a mapping, an earlier proposal or a name. Empty when no run is active."""
    run = GlossaryRunRepository(session).active(feed.id)
    if run is None:
        return set()
    profile = FeedProfileRepository(session).get(run.profile_id)
    if run.reason == "structure_change":
        looked_at, sent_back = [c for c in profile.columns if c.name in set(run.columns)], ()
    else:
        looked_at, sent_back = profile.columns, run.columns
    return {c.name for c in new_columns(looked_at, profile.spec, sent_back=sent_back)
            if covered_by(c, glossary, mapped=mapped, asked=asked) is None}


def mapping_table(session: Session, feed: Feed, profile: FeedProfile | None) -> list[ColumnMapping]:
    """Read only. Per column: the current mapping, the pending proposal, or why there is none."""
    if feed.stage != "registered" or profile is None:
        return []
    mappings, proposals = MappingRepository(session), ProposalRepository(session)
    current = {m.source_field: m for m in mappings.current_for_feed(feed.id)}
    pending = {p.payload["source_field"]: p for p in proposals.list_for_feed(feed.id, "mapping", status="pending")}
    last_glossary = {p.payload["source_field"]: p for p in proposals.list_for_feed(feed.id, "glossary_element")}
    glossary = GlossaryRepository(session).list_current()
    with_builder = _asked_by_active_run(session, feed, set(current), set(last_glossary), glossary)
    rows = []
    for column in profile.columns:
        mapped, waiting = current.get(column.name), pending.get(column.name)
        why = None
        if mapped is None and waiting is None:
            why = _why_none(column, last_glossary=last_glossary.get(column.name), with_builder=with_builder,
                            glossary=glossary)
        rows.append(ColumnMapping(
            name=column.name, type=column.type, source_says=profile.spec.columns.get(column.name),
            mapped_to=mapped.element_key if mapped else None, mapped_version=mapped.version if mapped else None,
            pending=None if waiting is None else PendingMapping(
                proposal_id=waiting.id, candidates=waiting.payload["candidates"],
                recommended=waiting.payload["recommended"], reason=waiting.payload["reason"],
                origin=waiting.origin, requested_by=waiting.author),
            why_none=why, versions=mappings.history(feed.id, column.name) if mapped else []))
    return rows


def configuration_proposals(session: Session, *, kind: str | None = None, status: str | None = None,
                            feed_id: UUID | None = None) -> list[ProposalOnPage]:
    """Read only. The glossary_element and mapping proposals, newest first, with their feed and decisions."""
    proposals = ProposalRepository(session)
    found = [p for k in ((kind,) if kind else CONFIGURATION_KINDS) for p in proposals.list(status=status, kind=k)
             if feed_id is None or p.feed_id == feed_id]
    found.sort(key=lambda p: (p.created_at, str(p.id)), reverse=True)
    return [proposal_on_page(session, p.id) for p in found]


def proposal_on_page(session: Session, proposal_id: UUID) -> ProposalOnPage:
    proposals = ProposalRepository(session)
    p = proposals.get(proposal_id)
    feeds = FeedRepository(session)
    try:
        feed = feeds.get(p.feed_id)
        code, name, deleted = feed.code, feed.name, False
    except FeedNotFound:  # 7.9: a proposal a glossary element came from outlives its deleted feed
        gone = feeds.deletion_of(p.feed_id)
        code, name, deleted = (gone.code, gone.name, True) if gone else ("deleted feed", "deleted feed", True)
    return ProposalOnPage(
        id=p.id, kind=p.kind, status=p.status, created_at=p.created_at, decided_at=p.decided_at, feed_id=p.feed_id,
        feed_code=code, feed_name=name, feed_deleted=deleted,
        column=p.payload.get("source_field") or p.payload.get("rule_key") or "", payload=p.payload,
        reason=p.payload.get("reason", ""), required_approver_roles=p.required_approver_roles,
        decisions=proposals.approvals(p.id))


def feed_page(session: Session, feed: Feed, catalogue: SourceCatalogue) -> FeedPage:
    try:
        source = SourceSummary.of(catalogue.get(feed.source_code)) if feed.source_code else None
    except UnknownSource:
        source = None
    choices, requirements = SourceChoiceRepository(session), RequirementRepository(session)
    rows = []
    for requirement_id in choices.requirements_selecting(feed.id):
        requirement, choice = requirements.get(requirement_id), choices.current(requirement_id)
        rows.append(FeedRequirement(id=requirement.id, title=requirement.title, status=requirement.status,
                                    requester_id=requirement.requester_id, raised_at=requirement.created_at,
                                    basis=choice.basis,
                                    accepted_conditions=choice.accepted_conditions))
    profiles = FeedProfileRepository(session).history(feed.id)
    keep = keep_reasons(session, feed.id)
    latest = profiles[-1] if profiles else None
    undeclared = missing = []
    if latest is not None:
        in_file = [c.name for c in latest.columns]
        undeclared = [n for n in in_file if n not in latest.spec.columns]
        missing = [n for n in latest.spec.columns if n not in in_file] if in_file else []
    proposal = summary_of(session, feed_id=feed.id, profile_id=latest.id) if latest else None
    summary = None if proposal is None else ProfileSummary(
        proposal_id=proposal.id, log_id=proposal.proposal_log_id, profile_id=latest.id, **{
            k: proposal.payload[k] for k in ("summary", "recommended_outcome", "gaps", "reasons")},
        **_key_part(proposal.payload))
    signoffs = FeedSignoffRepository(session).history(feed.id)
    last_file = SourceFetchRepository(session).latest(feed.id)
    schedules = FeedScheduleRepository(session).list_for_feed(feed.id)
    has_file = SourceFetchRepository(session).latest_fetched(feed.id) is not None

    next_action: FeedAction | None = None
    if feed.stage == "candidate" and has_file:
        if latest is None:
            next_action = "profile"
        elif proposal is None:
            next_action = "summarise"
        elif proposal.status == "pending":
            next_action = "sign_off"
        elif signoffs and signoffs[-1].profile_id == latest.id and signoffs[-1].outcome != "rejected":
            next_action = "register"
    return FeedPage(
        feed=feed, source=source, requirements=rows, last_file=last_file, profile=latest,
        undeclared_columns=undeclared, missing_columns=missing,
        profiles=[ProfileOnPage(version=p.version, outcome=p.outcome, at=p.created_at, id=p.id, keep_reason=keep[p.id])
                  for p in profiles],
        erasures=erasures_of(session, feed.id), schedule=schedules[-1] if schedules else None, schedules=schedules,
        summary=summary, summary_status=proposal.status if proposal else None, signoffs=signoffs,
        registration=FeedRegistrationRepository(session).current(feed.id), next_action=next_action,
        glossary_run=GlossaryRunRepository(session).latest(feed.id), columns=mapping_table(session, feed, latest),
        rules=_rules_on_page(session, feed), go_live=_go_live_on_page(session, feed, utc_today()),
        loads=[load_on_page(session, load) for load in LoadRepository(session).list_for_feed(feed.id)[:LOADS_ON_PAGE]],
        product=ProductRepository(session).for_feed(feed.id), parked_columns=parked_columns(session, feed.id),
        not_loaded=(not_loaded := columns_not_loaded(session, feed.id)), pending_holds=not_loaded.on_hold,
        coverage_titles={c.requirement_id: requirements.get(c.requirement_id).title
                         for c in (latest.coverage if latest else [])},
        issues=latest.issues if latest else [], transformations=_transformations_on_page(session, feed),
        todo_actions=[TodoAction(**{k: a[k] for k in ("proposal_id", "action", "columns", "reason")})
                      for a in todo_actions(session, feed.id)],
        pending_glossary=_pending_glossary(session, feed), exception_waits=_exception_waits(session, feed),
        open_defects_by_assignee=_open_defects_by_assignee(session, feed))


FeedPage.model_rebuild()  # its phase 6 sections are declared below it
