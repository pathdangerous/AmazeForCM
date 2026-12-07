"""The Masters page: the security master, read only (phase 7.37a; plan docs/plans/phase-7.37a.md, A19). No model call, no write.

securities_list(q)       securities_listed: internal ID, NAME, TICKER, ID_ISIN, SECURITY_TYP, COUNTRY and whether the
                         security was in the latest load; q (case-insensitive) matches the internal ID, the name, the ticker
                         or any current cross-reference value.
security_detail(id)      security_shown: Bhupen's sections in order, A as the cross-reference list, then B, C, D, E and J;
                         each field with its current value, the load that last changed it and its history (each change:
                         version, load, value); the security's events and the loads named. SecurityNotFound (404) else.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.repositories.errors import SecurityNotFound
from core.repositories.masters import SECTION_ROWS, MasterRepository
from core.repositories.tables import FeedRow, LoadRow, SecurityEventRow, SecurityRow, SecurityXrefRow
from core.steps.master_sections import load_sections
from core.steps.result import StepResult


class SecurityListed(BaseModel):
    internal_id: str
    provider: str
    provider_id: str
    name: Any = None
    ticker: Any = None
    isin: str | None = None
    security_type: Any = None
    country: Any = None
    in_latest_load: bool


class SecuritiesListed(StepResult):
    outcome: Literal["securities_listed"] = "securities_listed"
    total: int
    securities: list[SecurityListed]


class FieldChange(BaseModel):
    version: int
    load_id: UUID
    value: Any
    invalid_reason: str | None = None  # 7.37b: an identifier that failed its check (never matched)


class FieldShown(BaseModel):
    mnemonic: str
    description: str
    value: Any = None
    load_id: UUID | None = None  # the load that last changed the value; None: never delivered
    history: list[FieldChange]


class SectionShown(BaseModel):
    section: str
    title: str
    table: str
    fields: list[FieldShown]


class EventShown(BaseModel):
    event: str
    load_id: UUID
    at: datetime


class LoadShown(BaseModel):
    id: UUID
    received_at: datetime | None


class DecisionNamed(BaseModel):
    """7.37b: a person's decision on a match conflict that names this security."""

    conflict_id: UUID
    decision: str
    decided_by: str
    at: datetime
    load_id: UUID


class SecurityShown(StepResult):
    outcome: Literal["security_shown"] = "security_shown"
    internal_id: str
    provider: str
    provider_id: str
    feed_id: UUID
    feed_code: str
    first_load_id: UUID
    in_latest_load: bool
    sections: list[SectionShown]
    events: list[EventShown]
    loads: list[LoadShown]
    decisions: list[DecisionNamed] = []


def securities_list(session: Session, *, q: str | None) -> SecuritiesListed:
    repo = MasterRepository(session)
    fields = {i: f for i, (_, f) in repo.current_fields("security_master").items()}
    xref = repo.current_xref()
    values: dict[str, list[str]] = {}
    for (i, _), v in xref.items():
        values.setdefault(i, []).append(v)
    gone = repo.gone()
    wanted = (q or "").strip().lower()
    out = []
    for s in session.scalars(select(SecurityRow).order_by(SecurityRow.internal_id)):
        f = fields.get(s.internal_id, {})
        if wanted and not any(wanted in str(v).lower() for v in
                              (s.internal_id, f.get("NAME"), f.get("TICKER"), *values.get(s.internal_id, [])) if v is not None):
            continue
        out.append(SecurityListed(internal_id=s.internal_id, provider=s.provider, provider_id=s.provider_id,
                                  name=f.get("NAME"), ticker=f.get("TICKER"), isin=xref.get((s.internal_id, "ID_ISIN")),
                                  security_type=f.get("SECURITY_TYP"), country=f.get("COUNTRY"),
                                  in_latest_load=s.internal_id not in gone))
    return SecuritiesListed(total=len(out), securities=out)


def _changes(versions: list[tuple]) -> list[FieldChange]:
    """Each version whose value differs from the one before (the first one always). A tuple is (version, load, value) or,
    for an identifier, (version, load, value, invalid_reason)."""
    out: list[FieldChange] = []
    for version, load_id, value, *mark in versions:
        if not out or out[-1].value != value:
            out.append(FieldChange(version=version, load_id=load_id, value=value, invalid_reason=mark[0] if mark else None))
    return out


def _field(mnemonic: str, description: str, versions: list[tuple]) -> FieldShown:
    history = _changes(versions)
    last = history[-1] if history else None
    return FieldShown(mnemonic=mnemonic, description=description, value=last.value if last else None,
                      load_id=last.load_id if last else None, history=history)


def security_detail(session: Session, internal_id: str) -> SecurityShown:
    security = session.get(SecurityRow, internal_id)
    if security is None:
        raise SecurityNotFound(f"No security {internal_id}.")
    x = SecurityXrefRow
    xref: dict[str, list[tuple]] = {}
    for row in session.scalars(select(x).where(x.internal_id == internal_id).order_by(x.created_at)):
        kept = xref.setdefault(row.id_type, [])
        kept.append((len(kept) + 1, row.load_id, row.value, row.invalid_reason))
    versions = {table: list(session.scalars(select(row).where(row.internal_id == internal_id).order_by(row.version)))
                for table, row in SECTION_ROWS.items()}
    sections = []
    for s in load_sections()["sections"]:
        shown = []
        for f in s["fields"]:
            m = f["mnemonic"]
            if s["table"] == "security_xref":
                history = xref.get(m, [])
            else:
                history = [(v.version, v.load_id, v.fields[m]) for v in versions[s["table"]] if m in v.fields]
            shown.append(_field(m, f["description"], history))
        sections.append(SectionShown(section=s["section"], title=s["title"], table=s["table"], fields=shown))
    e = SecurityEventRow
    events = [EventShown(event=r.event, load_id=r.load_id, at=r.created_at)
              for r in session.scalars(select(e).where(e.internal_id == internal_id).order_by(e.created_at))]
    decisions = [DecisionNamed(conflict_id=c.id, decision=d.decision, decided_by=d.decided_by, at=d.created_at,
                               load_id=c.load_id) for c, d in MasterRepository(session).decisions_naming(internal_id)]
    load_ids = {security.first_load_id, *(c.load_id for s in sections for f in s.fields for c in f.history),
                *(ev.load_id for ev in events), *(d.load_id for d in decisions)}
    loads = [LoadShown(id=i, received_at=at) for i, at in
             session.execute(select(LoadRow.id, LoadRow.received_at).where(LoadRow.id.in_(load_ids))
                             .order_by(LoadRow.received_at))]
    return SecurityShown(internal_id=internal_id, provider=security.provider, provider_id=security.provider_id,
                         feed_id=security.feed_id, feed_code=session.get(FeedRow, security.feed_id).code,
                         first_load_id=security.first_load_id,
                         in_latest_load=internal_id not in MasterRepository(session).gone([internal_id]),
                         sections=sections, events=events, loads=loads, decisions=decisions)
