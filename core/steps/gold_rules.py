"""Masters -> Gold copy rules: who wins over whom, on what field (phase 7.37c; plan docs/plans/phase-7.37c.md, 14 to 17).

A person's setting (backend team), not an agent's proposal; no model call. One global sequence of versions (migration 0057
writes version 1): a default provider order and per-element overrides. In each order the first provider with a value wins
(a blank falls through); a provider not in the order never wins.

gold_rules_of(...)   gold_rules_shown: the version in force, every version and the known providers.
set_gold_rules(...)  gold_rules_saved (the next version, then the gold copy of every security recomputed in the same
                     transaction) or gold_rules_unchanged (the same rules: nothing written). Refused, before anything is
                     written (422): unknown_element, unknown_provider, duplicate_provider.

Locks: the advisory lock 'amaze_security_master' (the step), then 'amaze_gold_hierarchy' (the database's guard). The step
flushes; the caller commits.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from core.repositories.glossary import GlossaryRepository
from core.repositories.masters import MasterRepository
from core.steps.errors import StepInputError
from core.steps.gold_copy import recompute_gold
from core.steps.master_sections import PROVIDERS
from core.steps.result import StepResult
from ports.identity.base import User


class UnknownElement(StepInputError):
    outcome = "unknown_element"


class UnknownProvider(StepInputError):
    outcome = "unknown_provider"


class DuplicateProvider(StepInputError):
    outcome = "duplicate_provider"


class HierarchyVersion(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)

    version: int
    default_order: list[str]
    overrides: dict[str, list[str]]
    decided_by: str
    created_at: datetime


class GoldRulesShown(StepResult):
    outcome: Literal["gold_rules_shown"] = "gold_rules_shown"
    current: HierarchyVersion
    versions: list[HierarchyVersion]
    providers: list[str]


class GoldRulesSaved(StepResult):
    outcome: Literal["gold_rules_saved"] = "gold_rules_saved"
    version: HierarchyVersion
    gold: int  # gold rows written by the recompute


class GoldRulesUnchanged(StepResult):
    outcome: Literal["gold_rules_unchanged"] = "gold_rules_unchanged"
    current: HierarchyVersion


def gold_rules_of(session: Session) -> GoldRulesShown:
    """Read only."""
    versions = [HierarchyVersion.model_validate(v) for v in MasterRepository(session).hierarchies()]
    return GoldRulesShown(current=versions[-1], versions=versions, providers=list(PROVIDERS))


def _check_order(order: list[str], where: str) -> None:
    unknown = [p for p in order if p not in PROVIDERS]
    if unknown:
        raise UnknownProvider(f"{where}: {', '.join(unknown)} is not a provider ({', '.join(PROVIDERS)}).")
    twice = sorted({p for p in order if order.count(p) > 1})
    if twice:
        raise DuplicateProvider(f"{where}: {', '.join(twice)} is named more than once.")


def set_gold_rules(session: Session, *, default_order: list[str], overrides: dict[str, list[str]],
                   user: User) -> GoldRulesSaved | GoldRulesUnchanged:
    """The caller's role (backend team) is checked by the API; at least one provider per order by GoldRulesInput."""
    _check_order(default_order, "The default order")
    known = {e.key for e in GlossaryRepository(session).list_current()}
    for element, order in overrides.items():
        if element not in known:
            raise UnknownElement(f"{element} is not a glossary element.")
        _check_order(order, element)
    repo = MasterRepository(session)
    repo.lock()
    current = repo.current_hierarchy()
    if (list(current.default_order), dict(current.overrides)) == (default_order, overrides):
        return GoldRulesUnchanged(current=HierarchyVersion.model_validate(current))
    row = repo.add_hierarchy(version=current.version + 1, default_order=default_order, overrides=overrides,
                             decided_by=user.id)
    return GoldRulesSaved(version=HierarchyVersion.model_validate(row), gold=recompute_gold(session))
