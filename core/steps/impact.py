"""What depends on a feed, and on a glossary element (phase 7.23, T1; plan docs/plans/phase-7.23.md, assumptions 1 to 3 and 15).

Read only: no write, no model call (rule 4 logs a model call; none is made here). The same code answers "what is affected if this
changes" (core/steps/impact_of.py) and draws the lineage on the feed page.

feed_dependencies()      a feed: its product and the columns the product shows (each with the source column it comes from),
                         its consumers, the roles granted the product, the reports and recurring failure patterns that name
                         the feed, and the other feeds that map one of the same elements.
element_dependencies()   a glossary element: every feed that maps it, and every product column built on it.

A consumer is a person who asked for the feed (the requester of a requirement whose current choice selects it and that is
still onboarding, ready or access restricted: the definition step 12 uses) or who holds a grant on its product (the latest
event of the subject is a grant). The product's owner is listed apart and is not a consumer. A role grant is a role name:
the people holding the role are not listed. Names are compared in any case, as the engine does.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from core.domain.product import Product
from core.repositories.configuration import MappingRepository
from core.repositories.errors import FeedNotFound, UnknownGlossaryElement
from core.repositories.feeds import FeedRepository
from core.repositories.glossary import GlossaryRepository
from core.repositories.grants import ProductGrantRepository
from core.repositories.products import ProductRepository
from core.repositories.requirements import RequirementRepository
from core.repositories.source_choices import SourceChoiceRepository
from core.repositories.tables import MappingRow, ProductElementRow, ProductRow, ReportRow
from core.steps.patterns import analyse_failures
from core.steps.result import StepResult
from core.steps.s12_arrival import CONSUMER_STATUSES

REPORTS_SHOWN = 10
Names = Callable[[str], str]


class FeedRef(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    code: str
    name: str


class ProductColumn(BaseModel):
    """One column a consumer has: an element the product holds that the feed's current mappings still name."""

    model_config = ConfigDict(frozen=True)

    element_key: str
    name: str
    data_type: str
    source_column: str


class ProductRef(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    code: str
    name: str
    owner_id: str
    owner_name: str
    visibility: str
    columns: list[ProductColumn]


class Consumer(BaseModel):
    model_config = ConfigDict(frozen=True)

    user_id: str
    name: str
    reasons: list[str]  # why they depend on the feed, in words


class SharedWith(BaseModel):
    """Another feed that maps an element this feed maps."""

    model_config = ConfigDict(frozen=True)

    feed: FeedRef
    element_keys: list[str]


class ReportRef(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    kind: str
    subject_id: str
    period_start: date
    version: int


class PatternRef(BaseModel):
    model_config = ConfigDict(frozen=True)

    rule_key: str
    dimension: str
    value: str
    failing_loads: int
    loads_in_window: int


class FeedDependencies(StepResult):
    outcome: Literal["feed_dependencies"] = "feed_dependencies"
    feed: FeedRef
    product: ProductRef | None
    consumers: list[Consumer]
    granted_roles: list[str]
    reports: list[ReportRef]
    patterns: list[PatternRef]
    shared_with: list[SharedWith]


class ElementRef(BaseModel):
    model_config = ConfigDict(frozen=True)

    key: str
    name: str
    version: int
    data_type: str


class FeedMapsElement(BaseModel):
    model_config = ConfigDict(frozen=True)

    feed: FeedRef
    source_column: str


class ElementProductColumn(BaseModel):
    """A product that holds the element; `shown` is False when the feed's mappings no longer name it (nothing is deleted,
    it is only left out of what consumers see)."""

    model_config = ConfigDict(frozen=True)

    product_code: str
    product_name: str
    feed_code: str | None
    source_column: str | None
    shown: bool


class ElementDependencies(StepResult):
    outcome: Literal["element_dependencies"] = "element_dependencies"
    element: ElementRef
    feeds: list[FeedMapsElement]
    product_columns: list[ElementProductColumn]


class DependencyTargetNotFound(StepResult):
    outcome: Literal["dependency_target_not_found"] = "dependency_target_not_found"
    detail: str


FeedDependenciesResult = Annotated[FeedDependencies | DependencyTargetNotFound, Field(discriminator="outcome")]
ElementDependenciesResult = Annotated[ElementDependencies | DependencyTargetNotFound, Field(discriminator="outcome")]


def _feed_ref(feed) -> FeedRef:
    return FeedRef(id=feed.id, code=feed.code, name=feed.name)


def current_mapping(session: Session, feed_id: UUID) -> dict[str, str]:
    """{source column (lower case): element key} of the feed's current mappings."""
    return {m.source_field.lower(): m.element_key for m in MappingRepository(session).current_for_feed(feed_id)}


def product_columns(session: Session, product: Product) -> list[ProductColumn]:
    """The columns a consumer has: the product's elements that the feed's current mappings name, by source column."""
    glossary = GlossaryRepository(session)
    held = set(ProductRepository(session).elements_of(product.id))
    columns = []
    for m in MappingRepository(session).current_for_feed(product.feed_id):
        if m.element_key in held:
            element = glossary.get_current(m.element_key)
            columns.append(ProductColumn(element_key=m.element_key, name=element.name, data_type=element.data_type,
                                         source_column=m.source_field))
    return sorted(columns, key=lambda c: (c.element_key, c.source_column))


def _grants(session: Session, product_id: UUID) -> tuple[dict[str, str], list[str]]:
    """The current grants of a product: {user id: granted by} and the roles granted. The latest event of a subject wins."""
    latest = {}
    for event in ProductGrantRepository(session).events_for(product_id):  # oldest first, by seq
        latest[(event.subject_type, event.subject)] = event
    users = {e.subject: e.decided_by for (kind, _), e in latest.items() if kind == "user" and e.action == "grant"}
    roles = sorted(e.subject for (kind, _), e in latest.items() if kind == "role" and e.action == "grant")
    return users, roles


def consumers_of_feed(session: Session, feed_id: UUID, product: Product | None, names: Names) -> tuple[list[Consumer], list[str]]:
    """Requesters of the requirements that select the feed, then the users granted the product; one entry for a person who
    is both. Returns them with the roles granted the product."""
    reasons: dict[str, list[str]] = defaultdict(list)
    requirements = RequirementRepository(session)
    for requirement_id in SourceChoiceRepository(session).requirements_selecting(feed_id):
        requirement = requirements.get(requirement_id)
        if requirement.status in CONSUMER_STATUSES:
            reasons[requirement.requester_id].append(f"asked for “{requirement.title}”")
    roles: list[str] = []
    if product is not None:
        users, roles = _grants(session, product.id)
        for user, by in users.items():
            reasons[user].append(f"granted access by {names(by)}")
    return [Consumer(user_id=u, name=names(u), reasons=r) for u, r in reasons.items()], roles


def _reports_naming(session: Session, code: str) -> list[ReportRef]:
    query = (select(ReportRow).where(ReportRow.numbers.contains({"feeds": [{"feed_code": code}]}))
             .order_by(ReportRow.period_start.desc(), ReportRow.created_at.desc()).limit(REPORTS_SHOWN))
    return [ReportRef(id=r.id, kind=r.kind, subject_id=r.subject_id, period_start=r.period_start, version=r.version)
            for r in session.scalars(query)]


def _shared_with(session: Session, feed_id: UUID, keys: set[str]) -> list[SharedWith]:
    if not keys:
        return []
    found: dict[UUID, set[str]] = defaultdict(set)
    for row in current_mapping_rows(session, element_keys=keys):
        if row.feed_id != feed_id:
            found[row.feed_id].add(row.element_key)
    feeds = FeedRepository(session)
    return sorted((SharedWith(feed=_feed_ref(feeds.get(f)), element_keys=sorted(k)) for f, k in found.items()),
                  key=lambda s: s.feed.code)


def current_mapping_rows(session: Session, *, element_keys: set[str]) -> list[MappingRow]:
    """The latest mapping row of every (feed, source column) that names one of the elements."""
    newest = (select(MappingRow).ext(distinct_on(MappingRow.feed_id, MappingRow.source_field))
              .order_by(MappingRow.feed_id, MappingRow.source_field, MappingRow.version.desc()).subquery())
    latest = select(newest.c.id, newest.c.feed_id, newest.c.source_field, newest.c.element_key).where(
        newest.c.element_key.in_(element_keys))
    return list(session.execute(latest).all())


def all_current_mappings(session: Session) -> list[tuple[UUID, str, str]]:
    """(feed id, source column, element key) of every feed column's latest mapping."""
    newest = (select(MappingRow.feed_id, MappingRow.source_field, MappingRow.element_key)
              .ext(distinct_on(MappingRow.feed_id, MappingRow.source_field))
              .order_by(MappingRow.feed_id, MappingRow.source_field, MappingRow.version.desc()))
    return [(f, s, e) for f, s, e in session.execute(newest)]


def feed_dependencies(session: Session, feed_id: UUID, *, now: datetime | None, names: Names = str,
                      pattern_window_days: int = 90, pattern_min_loads: int = 3) -> FeedDependenciesResult:
    """Everything that depends on the feed. `now` is the end of the window the failure patterns read (the caller's clock)."""
    try:
        feed = FeedRepository(session).get(feed_id)
    except FeedNotFound:
        return DependencyTargetNotFound(detail=f"No feed with id {feed_id}")
    product = ProductRepository(session).for_feed(feed_id)
    consumers, roles = consumers_of_feed(session, feed_id, product, names)
    columns = product_columns(session, product) if product else []
    patterns, _always = analyse_failures(session, feed_ids=[feed_id], as_of=now or datetime.now(UTC),
                                         window_days=pattern_window_days, min_loads=pattern_min_loads)
    mapped = {m.element_key for m in MappingRepository(session).current_for_feed(feed_id)}
    return FeedDependencies(
        feed=_feed_ref(feed),
        product=None if product is None else ProductRef(
            id=product.id, code=product.code, name=product.name, owner_id=product.owner_id,
            owner_name=names(product.owner_id), visibility=product.visibility, columns=columns),
        consumers=consumers, granted_roles=roles, reports=_reports_naming(session, feed.code),
        patterns=[PatternRef(rule_key=p.rule_key, dimension=p.dimension, value=p.value, failing_loads=p.failing_loads,
                             loads_in_window=p.loads_in_window) for p in patterns if p.feed_id == feed_id],
        shared_with=_shared_with(session, feed_id, mapped))


def element_dependencies(session: Session, element_key: str) -> ElementDependenciesResult:
    """Every feed whose current mappings name the element, and every product that holds it."""
    try:
        element = GlossaryRepository(session).get_current(element_key)
    except UnknownGlossaryElement:
        return DependencyTargetNotFound(detail=f"No glossary element with key {element_key!r}")
    feeds = FeedRepository(session)
    rows = current_mapping_rows(session, element_keys={element_key})
    mapped = {r.feed_id: r.source_field for r in rows}
    holders = session.execute(
        select(ProductRow.code, ProductRow.name, ProductRow.feed_id)
        .join(ProductElementRow, ProductElementRow.product_id == ProductRow.id)
        .where(ProductElementRow.element_key == element_key).order_by(ProductRow.code)).all()
    codes = {f: feeds.get(f).code for f in mapped}
    in_products = []
    for code, name, feed_id in holders:
        source = mapped.get(feed_id)
        in_products.append(ElementProductColumn(
            product_code=code, product_name=name, feed_code=codes.get(feed_id) or (feeds.get(feed_id).code if feed_id else None),
            source_column=source, shown=source is not None))
    return ElementDependencies(
        element=ElementRef(key=element.key, name=element.name, version=element.version, data_type=element.data_type),
        feeds=sorted((FeedMapsElement(feed=_feed_ref(feeds.get(f)), source_column=s) for f, s in mapped.items()),
                     key=lambda m: m.feed.code),
        product_columns=in_products)
