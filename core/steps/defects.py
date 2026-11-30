"""What a person does to a defect (phase 7.25, T2; plan docs/plans/phase-7.25.md, assumptions 6 to 11, 13 and 20, and section 3).

raise_defect()     a source kind and ref, a title and a description: the evidence is built by code (core/steps/defect_sources.py)
                   and copied into the `raised` event. raised | already_open | source_not_found.
assign_defect(), move_defect(), set_defect_severity(), reopen_defect(), comment_defect()
                   one event each (an open defect that is assigned also moves open -> assigned). Each checks first and answers with
                   a typed outcome; the database guard (migration 0042) refuses the same moves for anything that gets past.

No model call: a defect is a record, never a proposal, and an agent never raises one (the DefectDrafterAgent only drafts text).
Locks (assumption 20): advisory only, the source lock before the defect lock. Notices: one per event per recipient, to the owner
and the assignee, never to the person who acted; a comment, a severity change and `already_open` tell nobody.
Repositories flush; the caller commits.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field
from sqlalchemy.orm import Session

from core.domain.defect import DEFECT_SEVERITIES, OPEN_STATUSES, REOPENABLE, Defect, allowed_moves
from core.repositories.defects import DefectRepository
from core.repositories.errors import DefectNotFound, FeedNotFound
from core.repositories.feed_registrations import FeedRegistrationRepository
from core.repositories.feeds import FeedRepository
from core.repositories.products import ProductRepository
from core.steps.defect_sources import Evidence, SourceMissing, evidence_of
from core.steps.errors import DefectTextRefused
from core.steps.impact_of import ImpactFound, ImpactRequest, NoImpact, impact_of
from core.steps.result import StepResult
from ports.config import Settings
from ports.identity.base import User
from ports.notify.base import Notifier

TITLE_MAX, DESCRIPTION_MAX, NOTE_MAX = 200, 4000, 2000
SEVERITY_OF_IMPACT = {"breaking": "high", "changed": "medium", "informational": "low"}  # assumption 10


# ---------------------------------------------------------------- typed outcomes (plan, section 3)


class Raised(StepResult):
    outcome: Literal["raised"] = "raised"
    defect: Defect
    told: list[str]


class AlreadyOpen(StepResult):
    outcome: Literal["already_open"] = "already_open"
    defect_id: UUID
    number: str
    status: str


class SourceNotFound(StepResult):
    outcome: Literal["source_not_found"] = "source_not_found"
    reason: str


class DefectChanged(StepResult):
    outcome: Literal["defect_changed"] = "defect_changed"
    defect: Defect
    told: list[str]


class DefectNotFoundResult(StepResult):
    outcome: Literal["defect_not_found"] = "defect_not_found"
    ref: str


class MoveNotAllowed(StepResult):
    outcome: Literal["move_not_allowed"] = "move_not_allowed"
    number: str
    status: str
    to: str
    allowed: list[str]
    reason: str


class ReasonRequired(StepResult):
    outcome: Literal["reason_required"] = "reason_required"
    number: str


class DuplicateTargetRequired(StepResult):
    outcome: Literal["duplicate_target_required"] = "duplicate_target_required"
    number: str
    reason: str


class AssigneeNotAllowed(StepResult):
    outcome: Literal["assignee_not_allowed"] = "assignee_not_allowed"
    assignee: str


class DefectIsTerminal(StepResult):
    outcome: Literal["defect_is_terminal"] = "defect_is_terminal"
    number: str
    status: str


class NotReopenable(StepResult):
    outcome: Literal["not_reopenable"] = "not_reopenable"
    number: str
    status: str


class NotExceptionManager(StepResult):
    """Phase 7.26: assigning, moving, changing the severity of and reopening a defect are the exception manager's."""

    outcome: Literal["not_exception_manager"] = "not_exception_manager"
    role: Literal["exception_manager"] = "exception_manager"
    action: str
    detail: str


def _needs_manager(user: User, action: str) -> NotExceptionManager | None:
    if "exception_manager" in user.roles:
        return None
    return NotExceptionManager(action=action, detail=f"{action.capitalize()} needs the exception manager role; "
                                                     f"{user.display_name} has {', '.join(user.roles)}.")


RaiseResult = Annotated[Raised | AlreadyOpen | SourceNotFound, Field(discriminator="outcome")]
ChangeResult = Annotated[DefectChanged | DefectNotFoundResult | MoveNotAllowed | ReasonRequired | DuplicateTargetRequired
                         | AssigneeNotAllowed | DefectIsTerminal | NotReopenable | AlreadyOpen | NotExceptionManager,
                         Field(discriminator="outcome")]


# ---------------------------------------------------------------- shared


def _text(value: str | None, name: str, *, maximum: int, required: bool) -> str:
    value = (value or "").strip()
    if required and not value:
        raise DefectTextRefused(f"A defect needs a {name}")
    if len(value) > maximum:
        raise DefectTextRefused(f"The {name} is longer than {maximum} characters")
    return value


def default_severity(session: Session, evidence: Evidence) -> str:
    """Assumption 10: the 7.23 impact of the source on the feed's product (nothing written): breaking is high, changed medium,
    informational or none low. A source with nothing to judge (a pipeline run, a manual defect) is medium. Never critical."""
    if evidence.change is None or evidence.feed_id is None:
        return "medium"
    result = impact_of(session, ImpactRequest(feed_id=evidence.feed_id, changes=[evidence.change]))
    if isinstance(result, ImpactFound):
        return SEVERITY_OF_IMPACT[result.severity]
    return "low" if isinstance(result, NoImpact) else "medium"


def _told(defect: Defect, actor: User) -> list[str]:
    """The owner and the assignee, each once, never the person who acted."""
    return [p for p in dict.fromkeys([defect.owner, defect.assignee]) if p and p != actor.id]


def _notify(notifier: Notifier, defect: Defect, actor: User, *, subject: str, body: str) -> list[str]:
    told = _told(defect, actor)
    for person in told:
        notifier.notify(recipient=person, subject=subject, body=body, link=f"#/defects/{defect.id}")
    return told


def _kind(defect: Defect) -> str:
    return defect.source_kind.replace("_", " ")


def _find(repo: DefectRepository, defect_id: UUID) -> Defect | DefectNotFoundResult:
    try:
        return repo.get(defect_id)
    except DefectNotFound:
        return DefectNotFoundResult(ref=str(defect_id))


# ---------------------------------------------------------------- raise


def _manual_evidence(session: Session, user: User, feed: str | None, rule_key: str | None, element_key: str | None):
    """A defect with no source in the tables: the person's own, with the feed (an id or a code), rule and element they name."""
    feed_id = None
    if feed:
        try:
            found = FeedRepository(session).get(UUID(feed)) if _is_uuid(feed) else FeedRepository(session).get_by_code(feed)
        except FeedNotFound:
            return SourceMissing(f"No feed has the id or code {feed!r}.")
        feed_id = found.id
    return Evidence("manual", f"manual|{uuid.uuid4()}", feed_id, (rule_key or "").strip() or None,
                    (element_key or "").strip() or None, None, {"entered_by": user.id})


def _is_uuid(text: str) -> bool:
    try:
        UUID(text)
        return True
    except ValueError:
        return False


def raise_defect(session: Session, *, user: User, source_kind: str, source_ref: str | None, title: str, description: str,
                 severity: str | None = None, feed: str | None = None, rule_key: str | None = None,
                 element_key: str | None = None, notifier: Notifier, settings: Settings | None = None,
                 now: datetime | None = None) -> RaiseResult:
    """Raise a defect on a source (assumptions 9 to 11). DefectTextRefused (422): a blank or too long title, a too long
    description, a severity that is not one of the four. The defect is never raised by an agent: a person presses Raise."""
    title = _text(title, "title", maximum=TITLE_MAX, required=True)
    description = _text(description, "description", maximum=DESCRIPTION_MAX, required=False)
    if severity is not None and severity not in DEFECT_SEVERITIES:
        raise DefectTextRefused(f"The severity is one of {', '.join(DEFECT_SEVERITIES)}")
    settings = settings or Settings(_env_file=None)
    now = now or datetime.now(UTC)
    if source_kind == "manual":
        found = _manual_evidence(session, user, feed, rule_key, element_key)
    else:
        found = evidence_of(session, source_kind, source_ref or "", settings=settings, now=now)
    if isinstance(found, SourceMissing):
        return SourceNotFound(reason=found.reason)

    repo = DefectRepository(session)
    repo.lock_source(found.source_kind, found.source_ref)
    existing = repo.open_for_source(found.source_kind, found.source_ref)
    if existing is not None:  # assumption 9: link this occurrence to the open defect instead of raising a second one
        repo.add_event(existing.id, "linked", from_value=None, to_value=None, actor=user.id, note=title,
                       detail={"evidence": found.data})
        return AlreadyOpen(defect_id=existing.id, number=existing.number, status=existing.status)

    feed_row = FeedRepository(session).get(found.feed_id) if found.feed_id else None
    product = ProductRepository(session).for_feed(found.feed_id) if found.feed_id else None
    registration = FeedRegistrationRepository(session).current(found.feed_id) if found.feed_id else None
    defect = repo.create(
        title=title, source_kind=found.source_kind, source_ref=found.source_ref,
        feed_id=found.feed_id, feed_code=feed_row.code if feed_row else None,
        product_id=product.id if product else None, product_code=product.code if product else None,
        rule_key=found.rule_key, element_key=found.element_key,
        severity=severity or default_severity(session, found),
        owner=(registration.owner_id if registration else None) or user.id, created_by=user.id,
        description=description, evidence=found.data)
    told = _notify(notifier, defect, user, subject=f"{defect.number} raised: {defect.title}",
                   body=f"{user.display_name} raised {defect.number} ({defect.severity}) on {defect.feed_code or 'no feed'}: "
                        f"{defect.title}")
    return Raised(defect=defect, told=told)


# ---------------------------------------------------------------- the events that follow


def assign_defect(session: Session, *, user: User, defect_id: UUID, assignee: str, lookup: Callable[[str], User | None],
                  notifier: Notifier) -> ChangeResult:
    """Assumption 7: an open defect that is assigned also moves open -> assigned (two events, one transaction)."""
    if (refused := _needs_manager(user, "assigning a defect")):
        return refused
    repo = DefectRepository(session)
    repo.lock(defect_id)
    defect = _find(repo, defect_id)
    if isinstance(defect, DefectNotFoundResult):
        return defect
    if defect.status not in OPEN_STATUSES:
        return DefectIsTerminal(number=defect.number, status=defect.status)
    person = lookup(assignee)
    if person is None or person.app != "backend":
        return AssigneeNotAllowed(assignee=assignee)
    if defect.assignee == assignee:
        return DefectChanged(defect=defect, told=[])
    repo.add_event(defect.id, "assigned", from_value=defect.assignee, to_value=assignee, actor=user.id)
    if defect.status == "open":
        repo.add_event(defect.id, "status", from_value="open", to_value="assigned", actor=user.id)
    now = repo.get(defect.id)
    told = _notify(notifier, now, user, subject=f"{now.number} assigned to {person.display_name}",
                   body=f"{user.display_name} assigned {now.number} to {person.display_name}: {now.title}")
    return DefectChanged(defect=now, told=told)


def move_defect(session: Session, *, user: User, defect_id: UUID, to: str, note: str | None = None,
                duplicate_of: str | None = None, notifier: Notifier) -> ChangeResult:
    """One `status` event. The moves are the lifecycle of assumption 6; `duplicate_of` is a number (DEF-0007) or an id."""
    if (refused := _needs_manager(user, "moving a defect")):
        return refused
    repo = DefectRepository(session)
    repo.lock(defect_id)
    defect = _find(repo, defect_id)
    if isinstance(defect, DefectNotFoundResult):
        return defect
    allowed = allowed_moves(defect.status)
    if to not in allowed:
        return MoveNotAllowed(number=defect.number, status=defect.status, to=to, allowed=allowed,
                              reason=f"A {defect.status.replace('_', ' ')} defect cannot go to {to.replace('_', ' ')}.")
    if to == "assigned" and defect.assignee is None:
        return MoveNotAllowed(number=defect.number, status=defect.status, to=to, allowed=allowed,
                              reason="Assign the defect to a person first.")
    note = _text(note, "note", maximum=NOTE_MAX, required=False) or None
    if to == "wont_fix" and note is None:
        return ReasonRequired(number=defect.number)
    related = None
    if to == "duplicate":
        related = _duplicate_target(repo, defect, duplicate_of)
        if isinstance(related, DuplicateTargetRequired):
            return related
    repo.add_event(defect.id, "status", from_value=defect.status, to_value=to, actor=user.id, note=note,
                   related_defect_id=related.id if related else None)
    now = repo.get(defect.id)
    told = _notify(notifier, now, user, subject=f"{now.number} is now {to.replace('_', ' ')}",
                   body=f"{user.display_name} moved {now.number} from {defect.status.replace('_', ' ')} to "
                        f"{to.replace('_', ' ')}: {now.title}" + (f" ({note})" if note else ""))
    return DefectChanged(defect=now, told=told)


def _duplicate_target(repo: DefectRepository, defect: Defect, ref: str | None) -> Defect | DuplicateTargetRequired:
    def refuse(reason: str) -> DuplicateTargetRequired:
        return DuplicateTargetRequired(number=defect.number, reason=reason)

    if not (ref or "").strip():
        return refuse("Name the defect this one duplicates (its number, such as DEF-0007).")
    try:
        target = repo.get(UUID(ref.strip())) if _is_uuid(ref.strip()) else repo.get_by_number(ref.strip().upper())
    except DefectNotFound:
        return refuse(f"No defect is {ref.strip()}.")
    return refuse("A defect cannot be a duplicate of itself.") if target.id == defect.id else target


def comment_defect(session: Session, *, user: User, defect_id: UUID, note: str) -> ChangeResult:
    """Any state; tells nobody."""
    note = _text(note, "comment", maximum=NOTE_MAX, required=True)
    repo = DefectRepository(session)
    repo.lock(defect_id)
    defect = _find(repo, defect_id)
    if isinstance(defect, DefectNotFoundResult):
        return defect
    repo.add_event(defect.id, "comment", from_value=None, to_value=None, actor=user.id, note=note)
    return DefectChanged(defect=defect, told=[])


def set_defect_severity(session: Session, *, user: User, defect_id: UUID, severity: str, note: str | None = None) -> ChangeResult:
    """An open defect only. The same severity writes nothing. Tells nobody."""
    if (refused := _needs_manager(user, "changing a defect's severity")):
        return refused
    if severity not in DEFECT_SEVERITIES:
        raise DefectTextRefused(f"The severity is one of {', '.join(DEFECT_SEVERITIES)}")
    repo = DefectRepository(session)
    repo.lock(defect_id)
    defect = _find(repo, defect_id)
    if isinstance(defect, DefectNotFoundResult):
        return defect
    if defect.status not in OPEN_STATUSES:
        return DefectIsTerminal(number=defect.number, status=defect.status)
    if defect.severity == severity:
        return DefectChanged(defect=defect, told=[])
    repo.add_event(defect.id, "severity", from_value=defect.severity, to_value=severity, actor=user.id,
                   note=_text(note, "note", maximum=NOTE_MAX, required=False) or None)
    return DefectChanged(defect=repo.get(defect.id), told=[])


def reopen_defect(session: Session, *, user: User, defect_id: UUID, notifier: Notifier) -> ChangeResult:
    """fixed, verified or closed back to open. Locks the source, then the defect; refused if another defect is open on the source."""
    if (refused := _needs_manager(user, "reopening a defect")):
        return refused
    repo = DefectRepository(session)
    found = _find(repo, defect_id)  # the source of a defect never changes: read it before the locks
    if isinstance(found, DefectNotFoundResult):
        return found
    repo.lock_source(found.source_kind, found.source_ref)
    repo.lock(defect_id)
    defect = repo.get(defect_id)
    if defect.status not in REOPENABLE:
        return NotReopenable(number=defect.number, status=defect.status)
    other = repo.open_for_source(defect.source_kind, defect.source_ref)
    if other is not None and other.id != defect.id:
        return AlreadyOpen(defect_id=other.id, number=other.number, status=other.status)
    repo.add_event(defect.id, "reopened", from_value=defect.status, to_value="open", actor=user.id)
    now = repo.get(defect.id)
    told = _notify(notifier, now, user, subject=f"{now.number} was reopened",
                   body=f"{user.display_name} reopened {now.number} ({_kind(now)} recurred or the fix did not hold): {now.title}")
    return DefectChanged(defect=now, told=told)
