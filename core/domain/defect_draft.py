"""What the DefectDrafterAgent sees and answers (phase 7.25, T3; plan docs/plans/phase-7.25.md, assumption 14).

The input is the code-made evidence of a source and nothing else (never the glossary, never another feed); the output is two texts
a person edits before pressing Raise. The agent is A1 and read only: it returns no proposal, and nothing here raises a defect.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from core.domain.common import NonBlank
from core.domain.defect import SourceKind


class DefectDraftInput(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source_kind: SourceKind
    feed_code: str | None
    rule_key: str | None
    element_key: str | None
    evidence: dict[str, Any]


class DefectDraftOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: NonBlank = Field(max_length=200)
    description: NonBlank = Field(max_length=4000)
