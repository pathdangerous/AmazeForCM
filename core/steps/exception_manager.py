"""The Exception manager's read (phase 7.24, T1; plan docs/plans/phase-7.24.md, assumptions 1 to 11).

Read only, no model call, no write. One row (a ManagedGroup) is one exception group of one held scheduled load (a rule key and
a value pattern, phase 7.14), across every registered or paused feed. Its status, one of seven, comes from the group's own
fix (core/steps/exceptions.py) and from the reruns of its load (loads with rerun_of_load_id, 7.14):

    open, fix_proposed, waiting_owner, referred_to_provider, resolved, rerun_held, rerun_released

`resolved` and `rerun_released` are closed: the default list leaves them out and `status=` brings them back. The counts by
status always carry all seven. `managed_groups()` is what Monitoring reads too (core/steps/monitoring.py).

# shortcut: one load_exceptions() walk per held load, so the queries grow with the number of held loads (a handful in the PoC);
# upgrade to one SQL pass over standard_records if a feed holds hundreds.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated, Literal, get_args
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from core.repositories.configuration import RuleRepository
from core.repositories.feed_registrations import FeedRegistrationRepository
from core.repositories.products import ProductRepository
from core.repositories.proposals import ProposalRepository
from core.repositories.rule_errors import RuleErrorRepository
from core.repositories.tables import FeedGoLiveRow, FeedRow, LoadRow
from core.steps.exceptions import GroupFixView, GroupState, SampleRow, all_groups
from core.steps.impact import consumers_of_feed
from core.steps.result import StepResult

ManagedStatus = Literal["open", "fix_proposed", "waiting_owner", "referred_to_provider", "resolved", "rerun_held",
                        "rerun_released"]
STATUSES: tuple[str, ...] = get_args(ManagedStatus)
OPEN_STATUSES = ("open", "fix_proposed", "waiting_owner", "referred_to_provider")
CLOSED_STATUSES = ("resolved", "rerun_released")
PAGE_SIZE = 25
_FROM_STATE: dict[str, ManagedStatus] = {
    "open": "open", "fix_pending": "fix_proposed", "waiting_for_owner": "waiting_owner", "referred": "referred_to_provider",
    "waived": "resolved", "transformation_approved": "resolved"}


def group_status(state: GroupState, *, rerun_released: bool, rerun_held: bool) -> ManagedStatus:
    """Assumption 3: a released rerun closes every group of its load; a fixed group of a load whose rerun is still held is
    rerun_held; any other group has the status of its own state."""
    if rerun_released:
        return "rerun_released"
    if rerun_held and state in ("waived", "transformation_approved"):
        return "rerun_held"
    return _FROM_STATE[state]


class Decision(BaseModel):
    model_config = ConfigDict(frozen=True)

    step: int
    role: str
    decided_by: str
    decision: str
    note: str | None
    at: datetime


class ManagedGroup(BaseModel):
    model_config = ConfigDict(frozen=True)

    load_id: UUID
    feed_id: UUID
    feed_code: str
    product_code: str | None
    rule_key: str
    rule_id: UUID | None  # the current rule's id (the Show rows button); None for the duplicate key or a rule no longer current
    description: str | None
    elements: list[str]
    group_key: str
    pattern: str
    rows_flagged: int
    samples: list[SampleRow]
    first_seen: datetime
    age_days: int
    received_at: datetime  # of the group's own load
    load_version: int | None  # the go-live (code) version the load ran under
    group_state: GroupState  # the group's own state (7.14), before any rerun is taken into account
    status: ManagedStatus
    next_role: str | None  # who decides or acts next (assumption 6)
    next_person: str | None  # the registered owner, when the next role is data_owner
    fix: GroupFixView | None
    decisions: list[Decision]
    consumers: int
    kind: Literal["exceptions", "rule_error"] = "exceptions"  # 7.33b: a rule that could not run, not flagged rows


class FeedCount(BaseModel):
    model_config = ConfigDict(frozen=True)

    feed_id: UUID
    feed_code: str
    groups: int


class RuleCount(BaseModel):
    model_config = ConfigDict(frozen=True)

    rule_key: str
    groups: int


class LoadCount(BaseModel):
    """A held load of the list, named for the Load filter: its feed, when it was received, its version."""

    model_config = ConfigDict(frozen=True)

    load_id: UUID
    feed_code: str
    received_at: datetime
    version: int | None
    groups: int


class Counts(BaseModel):
    model_config = ConfigDict(frozen=True)

    by_status: dict[str, int]
    by_feed: list[FeedCount]
    by_rule: list[RuleCount]
    by_load: list[LoadCount] = []


class ExceptionsFound(StepResult):
    outcome: Literal["exceptions_found"] = "exceptions_found"
    page: int
    page_size: int
    total: int  # the groups in the list, all pages
    as_of: datetime
    groups: list[ManagedGroup]
    counts: Counts


class NoExceptions(StepResult):
    outcome: Literal["no_exceptions"] = "no_exceptions"
    reason: Literal["no_held_load_has_exceptions", "nothing_matches_the_filters"]
    counts: Counts


class FeedNotFound(StepResult):
    outcome: Literal["feed_not_found"] = "feed_not_found"
    feed: str


ExceptionsResult = Annotated[ExceptionsFound | NoExceptions | FeedNotFound, Field(discriminator="outcome")]


def _next(status: ManagedStatus, fix: GroupFixView | None, owner: str | None) -> tuple[str | None, str | None]:
    """Who decides or acts next (assumption 6)."""
    if status == "rerun_released":
        return None, None
    if status == "waiting_owner":
        return "data_owner", owner
    if status == "fix_proposed" and fix is not None and fix.required_approver_roles:
        role = fix.required_approver_roles[min(fix.approvals, len(fix.required_approver_roles) - 1)]
        return role, owner if role == "data_owner" else None
    return "exception_manager", None


class Lineage:
    """The scheduled loads of some feeds and who reran whom (loads.rerun_of_load_id), read once."""

    def __init__(self, session: Session, feed_ids: Sequence[UUID]):
        self.loads = {row.id: row for row in session.execute(
            select(LoadRow.id, LoadRow.rerun_of_load_id, LoadRow.received_at, LoadRow.status).where(LoadRow.feed_id.in_(feed_ids)))}
        self.children: dict[UUID, list[UUID]] = defaultdict(list)
        for load in self.loads.values():
            if load.rerun_of_load_id is not None:
                self.children[load.rerun_of_load_id].append(load.id)

    def below(self, load_id: UUID) -> list[UUID]:
        """Every load that reruns this one, and every rerun of those."""
        found, todo = [], list(self.children.get(load_id, []))
        while todo:
            child = todo.pop()
            found.append(child)
            todo.extend(self.children.get(child, []))
        return found

    def root(self, load_id: UUID) -> UUID:
        while self.loads[load_id].rerun_of_load_id is not None:
            load_id = self.loads[load_id].rerun_of_load_id
        return load_id

    def released_by(self, load_id: UUID, as_of: datetime | None = None) -> bool:
        """A rerun of the load (or of a rerun) was released, by `as_of` when given."""
        return any(self.loads[i].status == "released" and (as_of is None or self.loads[i].received_at <= as_of)
                   for i in self.below(load_id))


def managed_groups(session: Session, *, now: datetime | None = None) -> list[ManagedGroup]:
    """Every exception group of every held scheduled load of a registered or paused feed, oldest first (assumptions 1, 2)."""
    now = now or datetime.now(UTC)
    held = session.execute(
        select(LoadRow.id, LoadRow.feed_id, FeedRow.code, LoadRow.received_at, FeedGoLiveRow.version)
        .join(FeedRow, FeedRow.id == LoadRow.feed_id)
        .outerjoin(FeedGoLiveRow, FeedGoLiveRow.id == LoadRow.go_live_id)
        .where(LoadRow.status == "held", LoadRow.purpose == "scheduled", FeedRow.stage.in_(("registered", "paused")))
        .order_by(LoadRow.received_at, LoadRow.id)).all()
    if not held:
        return []
    flagged = set(session.scalars(text("SELECT DISTINCT load_id FROM standard_records "
                                       "WHERE load_id = ANY(:loads) AND cardinality(flags) > 0"),
                                  {"loads": [h.id for h in held]}))
    broken = RuleErrorRepository(session).for_loads([h.id for h in held])  # 7.33b
    lineage = Lineage(session, list({h.feed_id for h in held}))
    proposals = ProposalRepository(session)
    per_feed: dict[UUID, tuple[str | None, str | None, dict[str, UUID], int]] = {}

    def about(feed_id: UUID):
        if feed_id not in per_feed:
            registration = FeedRegistrationRepository(session).current(feed_id)
            product = ProductRepository(session).for_feed(feed_id)
            rules = {r.rule_key: r.id for r in RuleRepository(session).current_for_feed(feed_id)}
            consumers, _roles = consumers_of_feed(session, feed_id, product, str)
            per_feed[feed_id] = (registration.owner_id if registration else None, product.code if product else None,
                                 rules, len(consumers))
        return per_feed[feed_id]

    out: list[ManagedGroup] = []
    for load_id, feed_id, feed_code, received_at, version in held:
        if load_id not in flagged and load_id not in broken:
            continue
        owner, product_code, rules, consumers = about(feed_id)
        below = [lineage.loads[i].status for i in lineage.below(load_id)]
        released, still_held = "released" in below, "held" in below
        first_seen = lineage.loads[lineage.root(load_id)].received_at
        for error in broken.get(load_id, []):  # 7.33b: one group per rule that could not run; fixed by a new rule version
            status = group_status("open", rerun_released=released, rerun_held=still_held)
            out.append(ManagedGroup(
                load_id=load_id, feed_id=feed_id, feed_code=feed_code, product_code=product_code, rule_key=error.rule_key,
                rule_id=rules.get(error.rule_key), description=f"Rule error: {error.rule_key}. {error.error}", elements=[],
                group_key=f"rule_error:{error.rule_key}", pattern="", rows_flagged=0, samples=[], first_seen=first_seen,
                age_days=max(0, (now - first_seen).days), status=status, group_state="open", received_at=received_at,
                load_version=version, next_role=_next(status, None, owner)[0], next_person=None, fix=None, decisions=[],
                consumers=consumers, kind="rule_error"))
        if load_id not in flagged:
            continue
        for group in all_groups(session, load_id):
            status = group_status(group.state, rerun_released=released, rerun_held=still_held)
            role, person = _next(status, group.fix, owner)
            decisions = [] if group.fix is None else [
                Decision(step=a.step, role=a.role, decided_by=a.decided_by, decision=a.decision, note=a.note,
                         at=a.created_at) for a in proposals.approvals(group.fix.proposal_id)]
            out.append(ManagedGroup(
                load_id=load_id, feed_id=feed_id, feed_code=feed_code, product_code=product_code, rule_key=group.rule_key,
                rule_id=rules.get(group.rule_key), description=group.description, elements=group.elements,
                group_key=group.group_key, pattern=group.pattern, rows_flagged=group.exceptions, samples=group.samples,
                first_seen=first_seen, age_days=max(0, (now - first_seen).days), status=status, group_state=group.state,
                received_at=received_at, load_version=version, next_role=role, next_person=person, fix=group.fix, decisions=decisions,
                consumers=consumers))
    out.sort(key=lambda g: (g.first_seen, -g.rows_flagged, g.feed_code, g.rule_key, g.pattern))
    return out


def _feed_id(session: Session, feed: str) -> UUID | None:
    try:
        return session.scalar(select(FeedRow.id).where(FeedRow.id == UUID(feed)))
    except ValueError:
        return session.scalar(select(FeedRow.id).where(FeedRow.code == feed))


def _counts(in_scope: Sequence[ManagedGroup], shown: Sequence[ManagedGroup]) -> Counts:
    by_status = {s: 0 for s in STATUSES}
    for g in in_scope:
        by_status[g.status] += 1
    by_feed: dict[UUID, FeedCount] = {}
    by_rule: dict[str, int] = defaultdict(int)
    by_load: dict[UUID, LoadCount] = {}
    for g in shown:
        by_feed.setdefault(g.feed_id, FeedCount(feed_id=g.feed_id, feed_code=g.feed_code, groups=0))
        by_feed[g.feed_id] = by_feed[g.feed_id].model_copy(update={"groups": by_feed[g.feed_id].groups + 1})
        by_rule[g.rule_key] += 1
        seen = by_load.get(g.load_id)
        by_load[g.load_id] = LoadCount(load_id=g.load_id, feed_code=g.feed_code, received_at=g.received_at,
                                       version=g.load_version, groups=(seen.groups if seen else 0) + 1)
    return Counts(by_status=by_status, by_feed=sorted(by_feed.values(), key=lambda c: (-c.groups, c.feed_code)),
                  by_load=sorted(by_load.values(), key=lambda c: (c.received_at, str(c.load_id))),
                  by_rule=[RuleCount(rule_key=k, groups=n) for k, n in sorted(by_rule.items(), key=lambda kv: (-kv[1], kv[0]))])


def list_exceptions(session: Session, *, feed: str | None = None, rule: str | None = None,
                    status: ManagedStatus | None = None, age: int | None = None, page: int = 1,
                    now: datetime | None = None, load: str | None = None) -> ExceptionsResult:
    """Read only. `feed` is a feed id or code, `rule` a rule key, `age` whole days (more than), `load` one held load's id (a
    load that is not one matches nothing). With no `status` the closed statuses are left out of the list (assumption 4)."""
    now = now or datetime.now(UTC)
    feed_id = None
    if feed is not None:
        feed_id = _feed_id(session, feed)
        if feed_id is None:
            return FeedNotFound(feed=feed)
    everything = managed_groups(session, now=now)
    in_scope = [g for g in everything if (feed_id is None or g.feed_id == feed_id) and (rule is None or g.rule_key == rule)
                and (age is None or g.age_days > age) and (load is None or str(g.load_id) == load)]
    shown = [g for g in in_scope if (g.status == status if status is not None else g.status not in CLOSED_STATUSES)]
    counts = _counts(in_scope, shown)
    if not everything:
        return NoExceptions(reason="no_held_load_has_exceptions", counts=counts)
    start = (max(1, page) - 1) * PAGE_SIZE
    visible = shown[start:start + PAGE_SIZE]
    if not visible:
        return NoExceptions(reason="nothing_matches_the_filters", counts=counts)
    return ExceptionsFound(page=max(1, page), page_size=PAGE_SIZE, total=len(shown), as_of=now, groups=visible, counts=counts)
