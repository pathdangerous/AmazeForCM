"""The lineage of a feed, and how much of the glossary is in use (phase 7.23, T5; plan docs/plans/phase-7.23.md).

feed_lineage()     file -> feed -> mapped elements -> product columns -> consumers, and the recent changes with their impact and
                   who approved them (from impact_records, which settle_impact() writes). Read only, no model call.
glossary_usage()   for each glossary element: how many feeds map it and how many product columns are built on it. An element
                   nothing uses has no entry.

A product column is an element the product holds that the feed's current mappings still name (core/steps/impact.py).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.repositories.configuration import MappingRepository
from core.repositories.errors import FeedNotFound
from core.repositories.feeds import FeedRepository
from core.repositories.glossary import GlossaryRepository
from core.repositories.impact_records import ImpactRecordRepository
from core.repositories.loads import LoadRepository
from core.repositories.products import ProductRepository
from core.repositories.tables import ProductElementRow, ProductRow
from core.steps.impact import (
    Consumer,
    DependencyTargetNotFound,
    FeedRef,
    Names,
    all_current_mappings,
    consumers_of_feed,
    product_columns,
)
from core.steps.result import StepResult

RECENT_CHANGES = 20


class LineageFile(BaseModel):
    model_config = ConfigDict(frozen=True)

    source_ref: str | None
    last_received_at: datetime | None


class LineageColumn(BaseModel):
    model_config = ConfigDict(frozen=True)

    source_column: str
    element_key: str
    element_name: str
    in_product: bool  # the product holds the element: a consumer has this column


class LineageProduct(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: str
    name: str


class RecentChange(BaseModel):
    model_config = ConfigDict(frozen=True)

    at: datetime
    kind: str
    severity: str
    summary: str
    approved_by: str
    approved_by_name: str
    told: int  # consumers notified


class FeedLineage(StepResult):
    outcome: Literal["feed_lineage"] = "feed_lineage"
    feed: FeedRef
    file: LineageFile
    columns: list[LineageColumn]
    product: LineageProduct | None
    consumers: list[Consumer]
    recent_changes: list[RecentChange]


FeedLineageResult = Annotated[FeedLineage | DependencyTargetNotFound, Field(discriminator="outcome")]


def feed_lineage(session: Session, feed_id: UUID, *, names: Names = str) -> FeedLineageResult:
    try:
        feed = FeedRepository(session).get(feed_id)
    except FeedNotFound:
        return DependencyTargetNotFound(detail=f"No feed with id {feed_id}")
    product = ProductRepository(session).for_feed(feed_id)
    held = {c.element_key for c in product_columns(session, product)} if product else set()
    glossary = GlossaryRepository(session)
    columns = [LineageColumn(source_column=m.source_field, element_key=m.element_key,
                             element_name=glossary.get_current(m.element_key).name, in_product=m.element_key in held)
               for m in MappingRepository(session).current_for_feed(feed_id)]
    last = next((x for x in LoadRepository(session).list_for_feed(feed_id) if x.purpose == "scheduled"), None)
    consumers, _roles = consumers_of_feed(session, feed_id, product, names)
    changes = [RecentChange(at=r.created_at, kind=r.kind, severity=r.severity, summary=r.summary, approved_by=r.approved_by,
                            approved_by_name=names(r.approved_by), told=len(r.detail.get("told", [])))
               for r in ImpactRecordRepository(session).list_for_feed(feed_id, RECENT_CHANGES)]
    return FeedLineage(
        feed=FeedRef(id=feed.id, code=feed.code, name=feed.name),
        file=LineageFile(source_ref=feed.source_ref, last_received_at=last.received_at if last else None),
        columns=columns, product=None if product is None else LineageProduct(code=product.code, name=product.name),
        consumers=consumers, recent_changes=changes)


class ElementUsage(BaseModel):
    model_config = ConfigDict(frozen=True)

    feeds: int
    product_columns: int


def glossary_usage(session: Session) -> dict[str, ElementUsage]:
    feeds_of: dict[str, set[UUID]] = defaultdict(set)
    for feed_id, _field, key in all_current_mappings(session):
        feeds_of[key].add(feed_id)
    product_of = dict(session.execute(select(ProductRow.feed_id, ProductRow.id).where(ProductRow.feed_id.is_not(None))).all())
    held = {(p, k) for p, k in session.execute(select(ProductElementRow.product_id, ProductElementRow.element_key))}
    return {key: ElementUsage(feeds=len(feeds),
                              product_columns=sum((product_of.get(f), key) in held for f in feeds))
            for key, feeds in feeds_of.items()}
