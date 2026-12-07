"""Masters -> Match conflicts: a person decides each conflict, once (phase 7.37b, T3; plan A11 to A15). No model call.

conflicts_list(status)    conflicts_listed: each conflict (open, decided or both), newest first, with its record by
                          Bloomberg mnemonic, what each matching step named, the internal IDs offered (with their names),
                          whether a new security may be made, and its decision if any; `open` counts the undecided.
decide_conflict(...)      conflict_decided. Same as <internal ID>: the record is mastered into that security as of its load
                          (its identifiers join the cross-reference; a section version only where a value differs). New
                          security: the next internal ID, from the record. Refused: conflict_not_found (404),
                          conflict_already_decided (409), choice_not_offered (422: an internal ID the conflict did not
                          name, or a new security where its FIGI already is one).

Locks: the feed row, then the advisory lock 'amaze_security_master'; the decision is read after both. The step flushes; the
caller commits. A person's decision (backend team), never an agent's.

Phase 7.37c: a conflict's provider is the provider of its feed's latest master-source version that names one. Deciding a
Refinitiv conflict writes Refinitiv's own copy (security_source_values); a New security is a Refinitiv security (its
provider id the PERM_ID).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy.orm import Session

from core.repositories.errors import ConflictAlreadyDecided, ConflictNotFound
from core.repositories.feeds import FeedRepository
from core.repositories.master_sources import MasterSourceRepository
from core.repositories.masters import MasterRepository
from core.steps.errors import StepInputError
from core.steps.gold_copy import recompute_gold
from core.steps.master_sections import PROVIDER, PROVIDER_IDS, load_sections
from core.steps.mastering import known_ids, write_records
from core.steps.result import StepResult
from ports.identity.base import User


class ChoiceNotOffered(StepInputError):
    outcome = "choice_not_offered"


class ConflictDecided(StepResult):
    outcome: Literal["conflict_decided"] = "conflict_decided"
    conflict_id: UUID
    decision: Literal["same_as", "new_security"]
    internal_id: str
    versions: int
    gold: int = 0  # 7.37c: gold copy rows written for the security


class OptionShown(BaseModel):
    internal_id: str
    name: Any = None


class DecisionShown(BaseModel):
    decision: str
    internal_id: str
    decided_by: str
    at: datetime


class ConflictShown(BaseModel):
    id: UUID
    created_at: datetime
    load_id: UUID
    feed_id: UUID
    row_number: int
    provider: str  # 7.37c
    provider_id: str
    record: dict[str, Any]  # by Bloomberg mnemonic
    pointed: list[dict[str, Any]]
    options: list[OptionShown]
    new_allowed: bool
    decision: DecisionShown | None


class ConflictsListed(StepResult):
    outcome: Literal["conflicts_listed"] = "conflicts_listed"
    open: int
    conflicts: list[ConflictShown]


def provider_of(session: Session, feed_id: UUID) -> str:
    """7.37c: the provider the feed was mastered as: its latest master-source version that names one (Bloomberg if none)."""
    named = [v.provider for v in MasterSourceRepository(session).list_for_feed(feed_id) if v.provider]
    return named[-1] if named else PROVIDER


def conflicts_list(session: Session, *, status: Literal["open", "decided"] | None = None) -> ConflictsListed:
    repo = MasterRepository(session)
    elements = load_sections()["elements"]
    names = {i: f.get("NAME") for i, (_, f) in repo.current_fields("security_master").items()}
    rows = repo.conflicts()
    providers: dict[UUID, str] = {}
    shown = []
    for c, d in rows:
        if (status == "open" and d is not None) or (status == "decided" and d is None):
            continue
        if c.feed_id not in providers:
            providers[c.feed_id] = provider_of(session, c.feed_id)
        shown.append(ConflictShown(
            id=c.id, created_at=c.created_at, load_id=c.load_id, feed_id=c.feed_id, row_number=c.row_number,
            provider=providers[c.feed_id], provider_id=c.provider_id,
            record={m: c.record.get(e) for m, e in elements.items() if e in c.record},
            pointed=c.pointed, options=[OptionShown(internal_id=i, name=names.get(i)) for i in c.options],
            new_allowed=c.new_allowed,
            decision=None if d is None else DecisionShown(decision=d.decision, internal_id=d.internal_id,
                                                          decided_by=d.decided_by, at=d.created_at)))
    return ConflictsListed(open=sum(1 for _, d in rows if d is None), conflicts=shown)


def decide_conflict(session: Session, *, conflict_id: UUID, decision: Literal["same_as", "new_security"],
                    internal_id: str | None, user: User) -> ConflictDecided:
    """The caller's role (backend team) is checked by the API."""
    repo = MasterRepository(session)
    conflict = repo.conflict(conflict_id)
    if conflict is None:
        raise ConflictNotFound(f"No match conflict {conflict_id}.")
    FeedRepository(session).lock(conflict.feed_id)
    repo.lock()
    provider = provider_of(session, conflict.feed_id)
    if repo.decision_of(conflict_id) is not None:
        raise ConflictAlreadyDecided("This conflict is already decided; a decision is never changed.")
    if decision == "same_as":
        if internal_id not in conflict.options:
            raise ChoiceNotOffered(f"{internal_id} is not one of the securities this conflict named: "
                                   f"{', '.join(conflict.options)}.")
    else:
        if not conflict.new_allowed or conflict.provider_id in known_ids(repo, provider):
            raise ChoiceNotOffered(f"A new security is not offered: {conflict.provider_id} already is a security's "
                                   f"{PROVIDER_IDS[provider][1]}.")
        internal_id = repo.new_security(provider=provider, provider_id=conflict.provider_id, feed_id=conflict.feed_id,
                                        load_id=conflict.load_id)
    versions = write_records(repo, provider=provider, feed_id=conflict.feed_id, load_id=conflict.load_id,
                             present={internal_id: conflict.record})
    gold = recompute_gold(session, [internal_id])  # 7.37c
    repo.add_decision(conflict_id=conflict_id, feed_id=conflict.feed_id, decision=decision, internal_id=internal_id,
                      decided_by=user.id)
    return ConflictDecided(conflict_id=conflict_id, decision=decision, internal_id=internal_id, versions=versions, gold=gold)
