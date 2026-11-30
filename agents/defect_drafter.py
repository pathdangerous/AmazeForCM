"""DefectDrafterAgent (phase 7.25, A1, read-only: no proposal, no approver).

It sees the evidence code collected for one defect source (core/steps/defect_sources.py) and drafts the defect's title and
description. A person reads and edits them and presses Raise: no defect is ever raised by an agent. The call is logged like every
model call (rule 4); it creates no proposal and no defect.
"""

from __future__ import annotations

from agents.base import Agent
from core.domain.defect_draft import DefectDraftInput, DefectDraftOutput


class DefectDrafterAgent(Agent):
    name = "DefectDrafterAgent"
    prompt_id = "defect_drafter"
    autonomy = "A1"
    approver_roles = ()
    input_schema = DefectDraftInput
    output_schema = DefectDraftOutput
