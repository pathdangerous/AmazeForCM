"""The references a person may give a rule (phase 7.32b; plan docs/plans/phase-7.32b.md, assumptions 7 and 8). Read only, no
model call.

A reference (feed code, element key) is offered for feed B when the feed is in B's current load dependencies (7.32a), it has a
released load and a product, the element is one of that product's elements, and B maps the element. The same list feeds
Rules -> Add: the `exists_in_feed` template (one per reference) and the references "Write the SQL myself" may tick. A person's
rule naming any other reference is refused (ManualItemRefused). The RuleRecommenderAgent is never offered these. Phase 7.38:
the RuleBuilderAgent is (Describe it: an `exists_in` condition may name only one of them; the compiler refuses any other,
`reference_not_allowed`), and the person who asked still decides the rule.
"""

from __future__ import annotations

from collections.abc import Iterable
from uuid import UUID

from sqlalchemy.orm import Session

from core.domain.rules import RuleReference, RuleTemplateOffer
from core.repositories.configuration import MappingRepository
from core.repositories.dependencies import DependencyRepository
from core.repositories.errors import ManualItemRefused
from core.repositories.loads import LoadRepository
from core.repositories.products import ProductRepository
from core.steps.rule_candidates import exists_in_feed_offer


def reference_options(session: Session, feed_id: UUID) -> list[RuleReference]:
    """Read only: the references feed `feed_id` may use, by dependency order, then element."""
    current = DependencyRepository(session).current(feed_id)
    if current is None:
        return []
    mapped = {m.element_key for m in MappingRepository(session).current_for_feed(feed_id)}
    products, loads = ProductRepository(session), LoadRepository(session)
    found: list[RuleReference] = []
    for dependency in current.depends_on:
        product = products.for_feed(dependency.feed_id)
        if product is None or loads.latest_released(dependency.feed_id) is None:
            continue
        found += [RuleReference(feed_code=dependency.code, element_key=key)
                  for key in sorted(set(products.elements_of(product.id)) & mapped)]
    return found


def reference_offers(session: Session, feed_id: UUID) -> list[RuleTemplateOffer]:
    """Read only: one `exists_in_feed` template per reference option."""
    return [exists_in_feed_offer(ref) for ref in reference_options(session, feed_id)]


def check_offered(session: Session, feed_id: UUID, references: Iterable[RuleReference]) -> None:
    """ManualItemRefused when a reference is not one the feed may use now."""
    allowed = set(reference_options(session, feed_id))
    other = [ref for ref in references if ref not in allowed]
    if other:
        named = ", ".join(f"{r.element_key} of {r.feed_code}" for r in other)
        raise ManualItemRefused(f"A rule may read only the released data of a feed this one depends on, for an element "
                                f"both have: {named} is not one")
