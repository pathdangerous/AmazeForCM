"""The gold copy: one security master built field by field from each provider's own copy (phase 7.37c; plan
docs/plans/phase-7.37c.md, 18 to 22). Deterministic code, no model call, no clock.

Each provider keeps its own copy: Bloomberg's is the 7.37a tables (section A from the current cross-reference row, B to J from
the version in force; a mnemonic in two sections is read from its first), Refinitiv's is security_source_values. For each
element of a security, the hierarchy in force (gold_hierarchies) names the order: the element's override, else the default.
The first provider in it whose value is not blank and not marked invalid wins; a provider not in the order never wins; no
provider with a value leaves the gold as it was.

recompute_gold() writes a security_gold row only when the gold value changes, or when the provider the row in force names no
longer holds that value or is no longer in the order: when the providers agree, a new hierarchy alone writes nothing. Every
row names the winning provider, the hierarchy version and the load (and feed) its value came from. The caller holds the
advisory lock 'amaze_security_master' (it is taken again here: the lock is re-entrant in one transaction). Flushes only.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from core.repositories.masters import SECTION_ROWS, MasterRepository
from core.steps.master_sections import PROVIDER, PROVIDERS, load_sections


@dataclass(frozen=True)
class Held:
    """One provider's value of one element of one security, and the load its row was written by."""

    value: Any
    load_id: UUID
    feed_id: UUID
    invalid: str | None = None

    @property
    def usable(self) -> bool:
        return not blank(self.value) and self.invalid is None


def blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def same(a: Any, b: Any) -> bool:
    """Equal values: numbers as numbers (2165.776 and "2165.7760000000"), anything else exactly."""
    if a == b:
        return True
    try:
        return Decimal(str(a).strip()) == Decimal(str(b).strip())
    except (InvalidOperation, ValueError):
        return False


def element_sections() -> dict[str, tuple[str, str]]:
    """element key -> (its first section, its Bloomberg mnemonic), in the section map's order."""
    sections = load_sections()
    out: dict[str, tuple[str, str]] = {}
    for s in sections["sections"]:
        for f in s["fields"]:
            out.setdefault(sections["elements"][f["mnemonic"]], (s["section"], f["mnemonic"]))
    return out


def provider_values(repo: MasterRepository, internal_ids: Iterable[str] | None) -> dict[str, dict[str, dict[str, Held]]]:
    """provider -> internal id -> element key -> what that provider's copy holds now."""
    ids = None if internal_ids is None else list(internal_ids)
    sections = load_sections()
    elements = sections["elements"]
    out: dict[str, dict[str, dict[str, Held]]] = {p: {} for p in PROVIDERS}
    bloomberg = out[PROVIDER]
    xref = repo.current_xref_rows(ids)
    versions = {table: repo.current_versions(table, ids) for table in SECTION_ROWS}
    for s in sections["sections"]:
        for f in s["fields"]:
            m, element = f["mnemonic"], elements[f["mnemonic"]]
            if s["table"] == "security_xref":
                for (i, id_type), row in xref.items():
                    if id_type == m:
                        bloomberg.setdefault(i, {}).setdefault(
                            element, Held(row.value, row.load_id, row.feed_id, row.invalid_reason))
            else:
                for i, row in versions[s["table"]].items():
                    if m in row.fields:
                        bloomberg.setdefault(i, {}).setdefault(element, Held(row.fields[m], row.load_id, row.feed_id))
    for provider in PROVIDERS:
        if provider == PROVIDER:
            continue
        for (i, element), row in repo.current_source_values(provider, internal_ids=ids).items():
            out[provider].setdefault(i, {})[element] = Held(row.value, row.load_id, row.feed_id, row.invalid_reason)
    return out


def winner(order: list[str], held: dict[str, Held]) -> tuple[str, Held] | None:
    for provider in order:
        if provider in held and held[provider].usable:
            return provider, held[provider]
    return None


def order_for(hierarchy: Any, element: str) -> list[str]:
    return list(hierarchy.overrides.get(element) or hierarchy.default_order)


def recompute_gold(session: Session, internal_ids: Iterable[str] | None = None) -> int:
    """The gold copy of these securities (None: every security) brought up to date. Returns the rows written."""
    repo = MasterRepository(session)
    repo.lock()
    hierarchy = repo.current_hierarchy()
    ids = repo.all_ids() if internal_ids is None else sorted(set(internal_ids))
    values = provider_values(repo, ids)
    current = repo.current_gold(ids)
    rows = []
    for internal_id in ids:
        held = {p: values[p].get(internal_id, {}) for p in PROVIDERS}
        for element in sorted({e for p in PROVIDERS for e in held[p]}):
            order = order_for(hierarchy, element)
            by_provider = {p: held[p][element] for p in PROVIDERS if element in held[p]}
            won = winner(order, by_provider)
            if won is None:
                continue
            provider, value = won
            now = current.get((internal_id, element))
            if now is not None and same(now.value, value.value):
                standing = by_provider.get(now.provider)
                if now.provider in order and standing is not None and standing.usable and same(standing.value, now.value):
                    continue  # the providers agree: the row in force still names a provider holding the value
            rows.append({"internal_id": internal_id, "element_key": element, "value": value.value, "provider": provider,
                         "hierarchy_version": hierarchy.version, "load_id": value.load_id, "feed_id": value.feed_id})
    repo.add_gold(rows)
    return len(rows)
