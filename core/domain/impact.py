"""The impact of a change (phase 7.23): the kinds of change and the severities that impact_records (migration 0041) and
core/steps/impact_of.py share. A test keeps this list equal to the change kinds impact_of() accepts."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, get_args
from uuid import UUID

from pydantic import BaseModel, ConfigDict

Severity = Literal["informational", "changed", "breaking"]
SEVERITIES: tuple[str, ...] = get_args(Severity)
RANK: dict[str, int] = {"informational": 0, "changed": 1, "breaking": 2}

IMPACT_KINDS: tuple[str, ...] = (
    "column_added", "column_removed", "column_type_changed", "column_ignored", "column_waiting_for_glossary", "mapping_changed",
    "element_version_changed", "glossary_import", "new_code_version", "schedule_changed", "feed_paused", "feed_deleted",
    "load_held", "delivery_missing", "delivery_late")


class ImpactRecord(BaseModel):
    """One stored change and its impact on one feed's product (impact_records)."""

    model_config = ConfigDict(from_attributes=True, frozen=True)

    id: UUID
    created_at: datetime
    change_key: str
    kind: str
    feed_id: UUID
    feed_code: str
    product_code: str
    severity: Severity
    approved_by: str
    summary: str
    detail: dict[str, Any]
