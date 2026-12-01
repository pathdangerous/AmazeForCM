"""What a query on one product needs, decided once and the same everywhere (phase 7.27; plan docs/plans/phase-7.27.md, section 7):
the product, the entitlement of this user (core/entitlement, rules only), the latest released load, and the columns in the
product's own order with their labels and types. Read only, no model call.

Every endpoint that returns rows or the dictionary's values asks here first, on every call: an earlier answer is never remembered.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from core.domain.glossary import GlossaryElement
from core.domain.product import ProductWithElements
from core.domain.query import NoReleasedData, QueryColumn, QueryNotEntitled, QueryProductNotFound
from core.repositories.glossary import GlossaryRepository
from core.steps.product_page import Freshness, IdentityLike, UserLike, _access, _by_code, _columns, _freshness, _IdsOnly, _labels

Refusal = QueryProductNotFound | QueryNotEntitled | NoReleasedData


@dataclass
class ProductContext:
    product: ProductWithElements
    load: Any  # the product's feed's latest released load
    freshness: Freshness
    columns: list[QueryColumn]  # the product's order, labelled as the downloads label them
    elements: dict[str, GlossaryElement]


def product_context(session: Session, *, code: str, user: UserLike, identity: IdentityLike | None = None) -> ProductContext | Refusal:
    product = _by_code(session, code)
    if product is None:
        return QueryProductNotFound(code=code)
    entitled, route = _access(session, [product], user, identity or _IdsOnly())[product.id]
    if not entitled:
        return QueryNotEntitled(route=route or "")
    freshness, load = _freshness(session, product)
    if load is None or freshness is None:
        return NoReleasedData()
    keys = _columns(session, product)
    elements = {e.key: e for e in GlossaryRepository(session).list_current() if e.key in set(keys)}
    labels = _labels(session, load.id)
    columns = [QueryColumn(key=k, label=labels.get(k) or elements[k].name, data_type=elements[k].data_type) for k in keys]
    return ProductContext(product=product, load=load, freshness=freshness, columns=columns, elements=elements)
