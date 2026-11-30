"""The impact of a pending change (phase 7.23, T2; plan docs/plans/phase-7.23.md, assumptions 4 to 14 and section 3).

impact_of(session, request)   given one or more pending changes, names what each touches and how: per affected product the
                              columns, the consumers (a count and names) and a severity. Code only: no model call, nothing
                              written (rule 4 has nothing to log), no clock. The answer is a typed result:
                              impact_found | no_impact | impact_target_not_found.

Severity: `breaking` a column a consumer has disappears or changes type, or the data goes away; `changed` a column's meaning,
or the refresh, changes; `informational` nothing a consumer has changes. A change that touches a feed is judged against the
feed's product (a feed has one) and its current mappings; a change to an element, against every product that holds it.
The panel in front of each approval shows this; it never blocks one (the tick is the browser's).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.domain.product import Product
from core.domain.schedule import ScheduleInput
from core.repositories.configuration import MappingRepository, RuleRepository
from core.repositories.errors import FeedNotFound, ProposalNotFound, UnknownGlossaryElement
from core.repositories.feeds import FeedRepository
from core.repositories.glossary import GlossaryRepository
from core.repositories.go_lives import GoLiveRepository
from core.repositories.products import ProductRepository
from core.repositories.proposals import ProposalRepository
from core.repositories.schedules import FeedScheduleRepository
from core.repositories.tables import MappingRow
from core.repositories.transformations import TransformationRepository
from core.steps.impact import (
    Names,
    ProductColumn,
    consumers_of_feed,
    current_mapping,
    current_mapping_rows,
    product_columns,
)
from core.steps.result import StepResult

Severity = Literal["informational", "changed", "breaking"]
RANK: dict[str, int] = {"informational": 0, "changed": 1, "breaking": 2}
ElementField = Literal["name", "domain", "data_type", "definition", "unit", "aliases"]
FIELD_SEVERITY: dict[str, Severity] = {"data_type": "breaking", "definition": "changed", "unit": "changed",
                                       "name": "informational", "domain": "informational", "aliases": "informational"}


# ---------------------------------------------------------------- the changes a person is about to approve


class _Change(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ColumnAdded(_Change):
    kind: Literal["column_added"] = "column_added"
    column: str


class ColumnRemoved(_Change):
    kind: Literal["column_removed"] = "column_removed"
    column: str


class ColumnTypeChanged(_Change):
    kind: Literal["column_type_changed"] = "column_type_changed"
    column: str
    was: str
    now: str


class ColumnIgnored(_Change):
    kind: Literal["column_ignored"] = "column_ignored"
    column: str


class ColumnWaitingForGlossary(_Change):
    kind: Literal["column_waiting_for_glossary"] = "column_waiting_for_glossary"
    column: str


class MappingChanged(_Change):
    kind: Literal["mapping_changed"] = "mapping_changed"
    column: str
    element_key: str  # the element the column would be mapped to


class ElementVersionChanged(_Change):
    kind: Literal["element_version_changed"] = "element_version_changed"
    element_key: str
    fields: list[ElementField]  # what differs between the element's current version and the next


class GlossaryImportUpdate(_Change):
    """The row of an uploaded glossary file (a glossary_import proposal): what differs is read from its payload."""

    kind: Literal["glossary_import"] = "glossary_import"
    proposal_id: UUID


class NewCodeVersion(_Change):
    """The next go-live: the feed's current configuration against the one the latest go-live pinned."""

    kind: Literal["new_code_version"] = "new_code_version"


class ScheduleChanged(_Change):
    kind: Literal["schedule_changed"] = "schedule_changed"
    schedule: ScheduleInput


class FeedPaused(_Change):
    kind: Literal["feed_paused"] = "feed_paused"


class FeedDeleted(_Change):
    kind: Literal["feed_deleted"] = "feed_deleted"


class LoadHeld(_Change):
    kind: Literal["load_held"] = "load_held"


class DeliveryMissing(_Change):
    kind: Literal["delivery_missing"] = "delivery_missing"


class DeliveryLate(_Change):
    kind: Literal["delivery_late"] = "delivery_late"


Change = Annotated[
    ColumnAdded | ColumnRemoved | ColumnTypeChanged | ColumnIgnored | ColumnWaitingForGlossary | MappingChanged
    | ElementVersionChanged | GlossaryImportUpdate | NewCodeVersion | ScheduleChanged | FeedPaused | FeedDeleted | LoadHeld
    | DeliveryMissing | DeliveryLate, Field(discriminator="kind")]
ELEMENT_KINDS = ("element_version_changed", "glossary_import")  # judged against every product that holds the element


class ImpactRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feed_id: UUID | None = None  # needed by every change except an element's
    changes: list[Change] = Field(min_length=1, max_length=50)


# ---------------------------------------------------------------- the answer


class AffectedColumn(BaseModel):
    model_config = ConfigDict(frozen=True)

    element_key: str
    name: str
    source_column: str | None
    severity: Severity
    effect: str  # in words, for the panel and the notice


class ConsumerSet(BaseModel):
    model_config = ConfigDict(frozen=True)

    count: int
    user_ids: list[str]
    names: list[str]


class ImpactItem(BaseModel):
    """One change on one product."""

    model_config = ConfigDict(frozen=True)

    change_kind: str
    summary: str
    feed_code: str
    product_code: str
    product_name: str
    severity: Severity
    columns: list[AffectedColumn]
    consumers: ConsumerSet


class ImpactFound(StepResult):
    outcome: Literal["impact_found"] = "impact_found"
    severity: Severity  # the highest of the items'
    items: list[ImpactItem]


class NoImpact(StepResult):
    outcome: Literal["no_impact"] = "no_impact"
    reason: str


class ImpactTargetNotFound(StepResult):
    outcome: Literal["impact_target_not_found"] = "impact_target_not_found"
    detail: str


ImpactResult = Annotated[ImpactFound | NoImpact | ImpactTargetNotFound, Field(discriminator="outcome")]


# ---------------------------------------------------------------- one change on one product


@dataclass
class _Effect:
    severity: Severity
    summary: str
    columns: list[AffectedColumn]


@dataclass
class _Ctx:
    session: Session
    feed_id: UUID
    feed_code: str
    product: Product
    columns: list[ProductColumn]  # what a consumer has now


def _ac(c: ProductColumn, severity: Severity, effect: str) -> AffectedColumn:
    return AffectedColumn(element_key=c.element_key, name=c.name, source_column=c.source_column, severity=severity,
                          effect=effect)


def _have(ctx: _Ctx, column: str) -> ProductColumn | None:
    return next((c for c in ctx.columns if c.source_column.lower() == column.lower()), None)


def _all_columns(ctx: _Ctx, severity: Severity, effect: str) -> list[AffectedColumn]:
    return [_ac(c, severity, effect) for c in ctx.columns]


def _column_added(ctx: _Ctx, ch: ColumnAdded) -> _Effect:
    return _Effect("informational", f"{ch.column} is a new column in the file. It is not loaded until it is mapped and a "
                   "go-live approves it, so no column a consumer has changes yet.", [])


def _column_gone(ctx: _Ctx, column: str, why: str, effect: str) -> _Effect:
    have = _have(ctx, column)
    if have is None:
        return _Effect("informational", f"{column} {why}. No product column is built on it, so no consumer's column changes.", [])
    return _Effect("breaking", f"{column} {why}. {have.name} is a column consumers have: {effect}.",
                   [_ac(have, "breaking", effect)])


def _column_removed(ctx: _Ctx, ch: ColumnRemoved) -> _Effect:
    return _column_gone(ctx, ch.column, "is missing from the delivery", "it disappears from the product")


def _column_ignored(ctx: _Ctx, ch: ColumnIgnored) -> _Effect:
    return _column_gone(ctx, ch.column, "would be left out and not loaded", "it disappears from the product")


def _type_changed(ctx: _Ctx, ch: ColumnTypeChanged) -> _Effect:
    have = _have(ctx, ch.column)
    if have is None:
        return _Effect("informational", f"{ch.column} changes type from {ch.was} to {ch.now}. No product column is built on "
                       "it, so no consumer's column changes.", [])
    effect = f"its type changes from {ch.was} to {ch.now}"
    return _Effect("breaking", f"{ch.column} changes type from {ch.was} to {ch.now}. {have.name} is a column consumers "
                   "have; anything reading it as the old type may break.", [_ac(have, "breaking", effect)])


def _waiting(ctx: _Ctx, ch: ColumnWaitingForGlossary) -> _Effect:
    return _Effect("informational", f"{ch.column} waits for a glossary element. It is not loaded, so no product column "
                   "changes.", [])


def _mapping_changed(ctx: _Ctx, ch: MappingChanged) -> _Effect | str:
    old = current_mapping(ctx.session, ctx.feed_id).get(ch.column.lower())
    if old == ch.element_key:
        return f"{ch.column} is already mapped to {ch.element_key}: nothing changes."
    joining = GlossaryRepository(ctx.session).get_current(ch.element_key)
    join = AffectedColumn(element_key=joining.key, name=joining.name, source_column=ch.column, severity="informational",
                          effect="joins the product at the next release")
    have = _have(ctx, ch.column)
    if have is None:
        return _Effect("informational", f"{ch.column} would be mapped to {joining.name}, which joins the product at the "
                       "next release.", [join])
    leave = _ac(have, "breaking", "leaves the product (the column is now another element)")
    return _Effect("breaking", f"{ch.column} would move from {have.name} to {joining.name}. {have.name} is a column "
                   "consumers have and it leaves the product.", [leave, join])


def _mapped_pairs(session: Session, ids: list[UUID]) -> set[tuple[str, str]]:
    rows = session.execute(select(MappingRow.source_field, MappingRow.element_key).where(MappingRow.id.in_(ids)))
    return {(f.lower(), e) for f, e in rows}


def _new_code_version(ctx: _Ctx, ch: NewCodeVersion) -> _Effect | str:
    session = ctx.session
    live = GoLiveRepository(session).latest(ctx.feed_id)
    if live is None:
        return f"{ctx.feed_code} has no go-live yet: nothing consumes it."
    before = _mapped_pairs(session, list(live.mapping_ids))
    after = {(m.source_field.lower(), m.element_key) for m in MappingRepository(session).current_for_feed(ctx.feed_id)}
    glossary = GlossaryRepository(session)
    source_of = {e: f for f, e in before}
    held = set(ProductRepository(session).elements_of(ctx.product.id))
    leaving = sorted({e for _, e in before} - {e for _, e in after})
    joining = sorted({e for _, e in after} - {e for _, e in before})
    columns = []
    for key in leaving:
        if key in held:
            columns.append(AffectedColumn(element_key=key, name=glossary.get_current(key).name, source_column=source_of[key],
                                          severity="breaking", effect="leaves the product with this version"))
    columns += [AffectedColumn(element_key=k, name=glossary.get_current(k).name,
                               source_column=next(f for f, e in after if e == k), severity="informational",
                               effect="joins the product with this version") for k in joining]
    rules = {r.id for r in RuleRepository(session).current_for_feed(ctx.feed_id)} != set(live.rule_ids)
    steps = {t.id for t in TransformationRepository(session).current_for_feed(ctx.feed_id)} != set(live.transformation_ids)
    parts = []
    if any(c.severity == "breaking" for c in columns):
        parts.append("a column consumers have leaves the product")
    if rules:
        parts.append("the rules differ, so different rows are flagged")
    if steps:
        parts.append("the cleaning steps differ, so values may change")
    if joining:
        parts.append("a new column joins the product")
    if not parts:
        return "The configuration is identical to the one the latest go-live approved."
    severity: Severity = ("breaking" if any(c.severity == "breaking" for c in columns)
                          else "changed" if (rules or steps) else "informational")
    return _Effect(severity, f"Version {live.version + 1} of the code: " + "; ".join(parts) + ".", columns)


def _schedule_changed(ctx: _Ctx, ch: ScheduleChanged) -> _Effect:
    current = FeedScheduleRepository(ctx.session).current(ctx.feed_id)
    to_one_time = ch.schedule.kind == "one_time" and current is not None and current.kind == "recurring"
    if to_one_time:
        return _Effect("changed", "The feed would stop being recurring: its product would no longer be refreshed.",
                       _all_columns(ctx, "changed", "no longer refreshed"))
    return _Effect("informational", f"The schedule would read: {ch.schedule.describe()}. The data itself does not change.", [])


def _simple(severity: Severity, summary: str, effect: str) -> Callable[[_Ctx, _Change], _Effect]:
    def run(ctx: _Ctx, _ch: _Change) -> _Effect:
        return _Effect(severity, summary, _all_columns(ctx, severity, effect) if effect else [])

    return run


HANDLERS: dict[str, Callable[[_Ctx, _Change], _Effect | str]] = {
    "column_added": _column_added, "column_removed": _column_removed, "column_type_changed": _type_changed,
    "column_ignored": _column_ignored, "column_waiting_for_glossary": _waiting, "mapping_changed": _mapping_changed,
    "new_code_version": _new_code_version, "schedule_changed": _schedule_changed,
    "feed_paused": _simple("changed", "The feed is paused: the product keeps its last release but is no longer refreshed.",
                           "no longer refreshed"),
    "feed_deleted": _simple("breaking", "The feed would be deleted: the product's data is no longer available.",
                            "the data is no longer available"),
    "load_held": _simple("changed", "The load was held, not released: the product was not refreshed. The data released "
                         "earlier stays available.", "not refreshed"),
    "delivery_missing": _simple("changed", "The expected delivery did not come: the product was not refreshed.",
                                "not refreshed"),
    "delivery_late": _simple("informational", "The delivery came after its window; the product is refreshed later than "
                             "expected.", ""),
}


def _consumer_set(session: Session, feed_id: UUID, product: Product, names: Names) -> ConsumerSet:
    consumers, _roles = consumers_of_feed(session, feed_id, product, names)
    return ConsumerSet(count=len(consumers), user_ids=[c.user_id for c in consumers], names=[c.name for c in consumers])


def _feed_items(session: Session, feed_id: UUID, change: Change, names: Names) -> list[ImpactItem] | str:
    feed = FeedRepository(session).get(feed_id)
    product = ProductRepository(session).for_feed(feed_id)
    if product is None:
        return f"{feed.code} has no product yet, so nobody consumes it."
    ctx = _Ctx(session=session, feed_id=feed_id, feed_code=feed.code, product=product, columns=product_columns(session, product))
    effect = HANDLERS[change.kind](ctx, change)
    if isinstance(effect, str):
        return effect
    severity = max([effect.severity, *(c.severity for c in effect.columns)], key=RANK.__getitem__)
    return [ImpactItem(change_kind=change.kind, summary=effect.summary, feed_code=feed.code, product_code=product.code,
                       product_name=product.name, severity=severity, columns=effect.columns,
                       consumers=_consumer_set(session, feed_id, product, names))]


def _changed_fields(session: Session, change: ElementVersionChanged | GlossaryImportUpdate) -> tuple[str, list[str]] | str:
    """(the element key, the fields that differ), or why nothing is to be judged."""
    if isinstance(change, ElementVersionChanged):
        return change.element_key, list(dict.fromkeys(change.fields))
    proposal = ProposalRepository(session).get(change.proposal_id)
    if proposal.kind != "glossary_import":
        raise ProposalNotFound(f"Proposal {change.proposal_id} is not a glossary file row")
    payload = proposal.payload
    if payload["label"] == "new":
        return "A new element: nothing is built on it yet."
    current = GlossaryRepository(session).get_current(payload["key"])
    proposed = payload["element"]

    def differs(field: str) -> bool:
        if field == "aliases":
            return sorted(proposed.get("aliases") or []) != sorted(current.aliases or [])
        return (proposed.get(field) or None) != (getattr(current, field) or None)

    return payload["key"], [f for f in ("name", "domain", "data_type", "definition", "unit", "aliases") if differs(f)]


def _element_items(session: Session, change: ElementVersionChanged | GlossaryImportUpdate, names: Names) -> list[ImpactItem] | str:
    found = _changed_fields(session, change)
    if isinstance(found, str):
        return found
    key, fields = found
    element = GlossaryRepository(session).get_current(key)
    if not fields:
        return f"Nothing differs from the current version of {element.name}."
    severity = max((FIELD_SEVERITY[f] for f in fields), key=RANK.__getitem__)
    what = ", ".join(f.replace("_", " ") for f in fields)
    items: list[ImpactItem] = []
    for row in sorted(current_mapping_rows(session, element_keys={key}), key=lambda r: (str(r.feed_id), r.source_field)):
        feed_id = row.feed_id
        product = ProductRepository(session).for_feed(feed_id)
        if product is None or key not in ProductRepository(session).elements_of(product.id):
            continue
        feed = FeedRepository(session).get(feed_id)
        column = AffectedColumn(element_key=key, name=element.name, source_column=row.source_field, severity=severity,
                                effect=f"its {what} would change")
        items.append(ImpactItem(
            change_kind=change.kind, summary=f"{element.name}: its {what} would change in version {element.version + 1}.",
            feed_code=feed.code, product_code=product.code, product_name=product.name, severity=severity, columns=[column],
            consumers=_consumer_set(session, feed_id, product, names)))
    return items or f"No product holds {element.name}, so no consumer has it."


def impact_of(session: Session, request: ImpactRequest, *, names: Names = str) -> ImpactResult:
    """Read only. What the pending changes touch, per affected product, and how badly."""
    items: list[ImpactItem] = []
    reasons: list[str] = []
    for change in request.changes:
        try:
            if change.kind in ELEMENT_KINDS:
                found = _element_items(session, change, names)  # type: ignore[arg-type]
            elif request.feed_id is None:
                return ImpactTargetNotFound(detail=f"A {change.kind} change needs a feed_id")
            else:
                found = _feed_items(session, request.feed_id, change, names)
        except FeedNotFound:
            return ImpactTargetNotFound(detail=f"No feed with id {request.feed_id}")
        except (UnknownGlossaryElement, ProposalNotFound) as error:
            return ImpactTargetNotFound(detail=str(error))
        (reasons.append(found) if isinstance(found, str) else items.extend(found))
    if not items:
        return NoImpact(reason=" ".join(dict.fromkeys(reasons)) or "Nothing a consumer has is touched.")
    return ImpactFound(severity=max((i.severity for i in items), key=RANK.__getitem__), items=items)
