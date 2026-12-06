"""The data a rule's references read (phase 7.32b; plan docs/plans/phase-7.32b.md, assumptions 2 to 4). No model (rule 2).

A rule may declare references, each (feed code, element key). Before a run, code reads each one here, once per table: the
element's distinct, non-empty values in that feed's latest released load (standard_records, as text). The sandbox loads them
as the table ref_<feed_code>_<element_key> before it is locked (Sandbox.load_reference); the rule's SQL never reads
another feed's records itself. A feed with no released load (or none with that element, or no such feed) is the typed
reference_not_released: in a scheduled load a rule error (7.33b), in any other load a failure.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from core.domain.rules import RuleReference
from core.repositories.errors import FeedNotFound, UnknownGlossaryElement
from core.repositories.feeds import FeedRepository
from core.repositories.glossary import GlossaryRepository
from core.repositories.loads import LoadRepository
from core.repositories.standard_records import StandardRecordRepository
from core.steps.result import StepResult


def not_released_text(feed_code: str) -> str:
    """The error a rule gets (its rule_errors row, or its failure) when one of its references is not released."""
    return f"reference not released: {feed_code}"


class ReferenceTable(BaseModel):
    model_config = ConfigDict(frozen=True)

    table: str
    feed_code: str
    element_key: str
    data_type: str  # the element's glossary type: the table's `value` is cast to it
    values: list[str]


class ReferenceNotReleased(StepResult):
    outcome: Literal["reference_not_released"] = "reference_not_released"
    table: str
    feed_code: str
    element_key: str
    reason: str

    @property
    def message(self) -> str:
        return not_released_text(self.feed_code)


ReferenceData = ReferenceTable | ReferenceNotReleased


def read_references(session: Session, references: Iterable[RuleReference]) -> dict[str, ReferenceData]:
    """Read only. One entry per table the references name, in the order first named."""
    found: dict[str, ReferenceData] = {}
    for ref in references:
        if ref.table not in found:
            found[ref.table] = _read(session, ref)
    return found


def _read(session: Session, ref: RuleReference) -> ReferenceData:
    def missing(reason: str) -> ReferenceNotReleased:
        return ReferenceNotReleased(table=ref.table, feed_code=ref.feed_code, element_key=ref.element_key, reason=reason)

    try:
        feed = FeedRepository(session).get_by_code(ref.feed_code)
        data_type = GlossaryRepository(session).get_current(ref.element_key).data_type
    except FeedNotFound:
        return missing(f"There is no feed {ref.feed_code}.")
    except UnknownGlossaryElement:
        return missing(f"There is no glossary element {ref.element_key}.")
    load = LoadRepository(session).latest_released(feed.id)
    if load is None:
        return missing(f"{ref.feed_code} has no released load.")
    values = StandardRecordRepository(session).distinct_values(load.id, ref.element_key)
    if not values:
        return missing(f"The latest released load of {ref.feed_code} has no value of {ref.element_key}.")
    return ReferenceTable(table=ref.table, feed_code=ref.feed_code, element_key=ref.element_key, data_type=data_type,
                          values=values)
