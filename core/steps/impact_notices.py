"""Record a change with impact, and tell each affected consumer once (phase 7.23, T4; plan docs/plans/phase-7.23.md, assumptions 7 to 10).

settle_impact()   for each product a change touches: write one `impact_records` row (unique per change and feed) and, only if the
                  row is new and the severity is changed or breaking, one in-app notice to each consumer, naming the product and
                  the columns. A second attempt (a reload, a retry, a rerun) finds the row and says nothing. Informational
                  changes are recorded and shown in the panel, but nobody is paged. A deleted feed is recorded; its own notice
                  ("Feed deleted") is the one the people get. No model call: the words are built from the impact by code.

The caller computes the impact BEFORE the change is applied (the old mapping, the previous go-live and the current element
version are still there) and calls this after the approval succeeded, in the same transaction. A rejection never calls it.
"""

from __future__ import annotations

from dataclasses import dataclass

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.domain.impact import RANK
from core.repositories.impact_records import ImpactRecordRepository
from core.repositories.proposals import ProposalRepository
from core.repositories.tables import FeedStatusEventRow
from core.steps.impact import Names
from core.steps.impact_of import (
    Change,
    ColumnAdded,
    ColumnIgnored,
    ColumnRemoved,
    ColumnTypeChanged,
    ImpactFound,
    ImpactItem,
    ImpactRequest,
    ImpactResult,
    MappingChanged,
    NewCodeVersion,
    impact_of,
)
from ports.notify.base import Notifier

NO_PAGING = ("feed_deleted",)  # told by the step that deletes the feed
STAYS_AVAILABLE = "The data released earlier stays available."


@dataclass(frozen=True)
class Settled:
    item: ImpactItem
    recorded: bool  # False: this change was recorded before
    told: list[str]  # the people notified now


def _names(item: ImpactItem) -> str:
    """The source columns a consumer is told about (the ones the change takes away or alters), in order."""
    seen = [c.source_column or c.name for c in item.columns if c.severity != "informational"]
    return ", ".join(dict.fromkeys(seen))


def _what(item: ImpactItem) -> str:
    """"data type" from "its data type would change" (an element's own change)."""
    effect = next((c.effect for c in item.columns), "")
    return effect.removeprefix("its ").removesuffix(" would change")


def subject_of(item: ImpactItem) -> str:
    product, columns, kind = item.product_name, _names(item), item.change_kind
    if kind == "column_type_changed":
        return f"{columns} in {product} changed type"
    if kind == "column_removed":
        return f"{columns} in {product} is missing from the delivery"
    if kind == "column_ignored":
        return f"{columns} in {product} is being left out"
    if kind == "mapping_changed":
        return f"{columns} in {product} will become another column"
    if kind in ("element_version_changed", "glossary_import"):
        return f"{columns} in {product}: its {_what(item)} changed in the glossary"
    if kind == "new_code_version":
        return f"{columns} in {product} leaves the product" if columns else f"{product} was updated"
    if kind == "schedule_changed":
        return f"{product} will no longer be refreshed"
    if kind == "feed_paused":
        return f"{product} is paused"
    if kind in ("load_held", "delivery_missing"):
        return f"{product} was not refreshed today"
    return f"{product} changed"


def body_of(item: ImpactItem) -> str:
    lines = "; ".join(f"{c.source_column or c.name}: {c.effect}" for c in item.columns if c.severity != "informational")
    tail = STAYS_AVAILABLE if item.change_kind in ("load_held", "delivery_missing", "feed_paused", "schedule_changed") else (
        "Check anything of yours that reads these columns." if item.severity == "breaking" else "")
    return " ".join(part for part in (f"{item.product_name}: {item.summary}", f"{lines}." if lines else "", tail) if part)


def settle_impact(session: Session, result: ImpactResult, *, source: str, approved_by: str, notifier: Notifier) -> list[Settled]:
    """`source` names what the change came from (a proposal id, a load id, a schedule version, an event id): with the kind and
    the feed it is the record's unique key. `approved_by` is a person, or `system` for a held load or a missing delivery."""
    if not isinstance(result, ImpactFound):
        return []
    records = ImpactRecordRepository(session)
    done: list[Settled] = []
    for item in result.items:
        pages = RANK[item.severity] >= RANK["changed"] and item.change_kind not in NO_PAGING
        told = list(item.consumers.user_ids) if pages else []
        new = records.add_once(
            change_key=f"{item.change_kind}:{source}:{item.feed_id}", kind=item.change_kind, feed_id=item.feed_id,
            feed_code=item.feed_code, product_code=item.product_code, severity=item.severity, approved_by=approved_by,
            summary=item.summary, detail={"item": item.model_dump(mode="json"), "told": told})
        if new:
            for person in told:
                notifier.notify(recipient=person, subject=subject_of(item), body=body_of(item), link=f"#/product/{item.product_code}")
        done.append(Settled(item=item, recorded=new, told=told if new else []))
    return done


# ---------------------------------------------------------------- the hooks of the approvals that touch a live feed


def judge(session: Session, feed_id: UUID | None, change: Change, names: Names = str) -> ImpactResult:
    """The impact of one pending change, read BEFORE it is applied."""
    return impact_of(session, ImpactRequest(feed_id=feed_id, changes=[change]), names=names)


def change_of_action(payload: dict) -> Change | None:
    """The change a drift action (a `profile_action` proposal) carries out; an action that touches no column has none. The
    browser makes the same reading for its panel (DriftSection.tsx)."""
    action, columns, params = payload.get("action"), payload.get("columns") or [], payload.get("params") or {}
    if not columns:
        return None
    column = columns[0]
    if action == "map_new_column":
        return ColumnAdded(column=column)
    if action == "review_missing_column":
        return ColumnRemoved(column=column)
    if action == "accept_type_change":
        return ColumnTypeChanged(column=column, was=str(params.get("from", "")), now=str(params.get("to", "")))
    if action == "exclude_column":
        return ColumnIgnored(column=column)
    return None


def impact_before_decision(session: Session, proposal_id: UUID, *, decision: str, choice: str | int | None,
                           names: Names = str) -> ImpactResult | None:
    """Only an approval of a drift action, a mapping or a go-live on a feed has an impact to settle. Read before the decision."""
    if decision != "approved":
        return None
    proposal = ProposalRepository(session).get(proposal_id)
    if proposal.feed_id is None:
        return None
    payload = proposal.payload
    if proposal.kind == "profile_action":
        change = change_of_action(payload)
    elif proposal.kind == "mapping":
        column = payload.get("source_field")
        element = choice if isinstance(choice, str) else payload.get("recommended")
        change = ColumnIgnored(column=column) if payload.get("excluded") else (
            MappingChanged(column=column, element_key=element) if column and element else None)
    elif proposal.kind == "review_summary":
        change = NewCodeVersion()
    else:
        change = None
    return None if change is None else judge(session, proposal.feed_id, change, names)


def settle_after_decision(session: Session, result: ImpactResult | None, proposal_id: UUID, *, approved_by: str,
                          notifier: Notifier) -> list[Settled]:
    """After the decision: only if the proposal is now approved (a rule's first step is not)."""
    if result is None or ProposalRepository(session).get(proposal_id).status != "approved":
        return []
    return settle_impact(session, result, source=str(proposal_id), approved_by=approved_by, notifier=notifier)


def latest_status_event(session: Session, feed_id: UUID) -> str:
    """The id of the feed's newest pause or resume event: what one pause is told apart by."""
    query = (select(FeedStatusEventRow.id).where(FeedStatusEventRow.feed_id == feed_id)
             .order_by(FeedStatusEventRow.at.desc()).limit(1))
    return str(session.scalar(query))
