"""The Masters page: the security master, read only (phase 7.37a; plan docs/plans/phase-7.37a.md, A19). No model call, no write.

securities_list(q)       securities_listed: internal ID, NAME, TICKER, ID_ISIN, SECURITY_TYP, COUNTRY and whether the
                         security was in the latest load; q (case-insensitive) matches the internal ID, the name, the ticker
                         or any current cross-reference value.
security_detail(id)      security_shown: Bhupen's sections in order, A as the cross-reference list, then B, C, D, E and J;
                         each field with its current value, the load that last changed it and its history (each change:
                         version, load, value); the security's events and the loads named. SecurityNotFound (404) else.

Phase 7.37c (plan docs/plans/phase-7.37c.md, 23 and 24): the list gains `providers` (B, R, B+R: whose copy holds the
security) and `disagree` (two providers hold different non-blank values of one element), and `disagree=True` keeps only those;
name, ticker, ISIN, type and country come from the gold copy, else from Bloomberg's fields. The detail gains `providers` and
`gold`: sections A to J (an element in two shows in the first), then "Other provider fields"; each field's gold value and
winner, each provider's value, whether they disagree, and its gold history (value, winner, hierarchy version, load, when).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.repositories.errors import SecurityNotFound
from core.repositories.glossary import GlossaryRepository
from core.repositories.masters import SECTION_ROWS, MasterRepository
from core.repositories.tables import FeedRow, LoadRow, SecurityEventRow, SecurityRow, SecurityXrefRow
from core.steps.gold_copy import Held, blank, element_sections, provider_values, same
from core.steps.master_sections import PROVIDERS, load_sections
from core.steps.result import StepResult

SHORT = {"bloomberg": "B", "refinitiv": "R"}  # 7.37c: the list's Providers column
OTHER = ("other", "Other provider fields")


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
    providers: str = ""  # 7.37c: "B", "R" or "B+R"
    disagree: bool = False  # 7.37c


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


class GoldChange(BaseModel):
    value: Any
    provider: str
    hierarchy_version: int
    load_id: UUID
    at: datetime


class GoldFieldShown(BaseModel):
    """7.37c: one element of the gold copy, each provider's value beside it."""

    element: str
    label: str  # the Bloomberg mnemonic, else the glossary element's name
    value: Any = None
    provider: str | None = None  # the winner; None: no provider holds a value
    values: dict[str, Any]  # provider -> its value (only the providers whose copy holds the element)
    disagree: bool
    history: list[GoldChange]


class GoldSectionShown(BaseModel):
    section: str  # A to J, or "other"
    title: str
    fields: list[GoldFieldShown]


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
    providers: list[str] = []  # 7.37c: whose copy holds the security
    gold: list[GoldSectionShown] = []  # 7.37c


def _disagree(held: dict[str, Held]) -> bool:
    values = [h.value for h in held.values() if not blank(h.value)]
    return any(not same(values[0], v) for v in values[1:])


def securities_list(session: Session, *, q: str | None, disagree: bool = False) -> SecuritiesListed:
    repo = MasterRepository(session)
    fields = {i: f for i, (_, f) in repo.current_fields("security_master").items()}
    xref = repo.current_xref()
    values: dict[str, list[str]] = {}
    for (i, _), v in xref.items():
        values.setdefault(i, []).append(v)
    copies = provider_values(repo, None)
    gold = {key: row.value for key, row in repo.current_gold().items()}
    gone = repo.gone()
    wanted = (q or "").strip().lower()
    out = []
    for s in session.scalars(select(SecurityRow).order_by(SecurityRow.internal_id)):
        i = s.internal_id
        f = fields.get(i, {})
        name, ticker = gold.get((i, "name"), f.get("NAME")), gold.get((i, "ticker"), f.get("TICKER"))
        if wanted and not any(wanted in str(v).lower() for v in (i, name, ticker, *values.get(i, [])) if v is not None):
            continue
        holding = [p for p in PROVIDERS if copies[p].get(i)]
        elements = {e for p in holding for e in copies[p][i]}
        differs = any(_disagree({p: copies[p][i][e] for p in holding if e in copies[p][i]}) for e in elements)
        if disagree and not differs:
            continue
        out.append(SecurityListed(internal_id=i, provider=s.provider, provider_id=s.provider_id, name=name, ticker=ticker,
                                  isin=gold.get((i, "isin"), xref.get((i, "ID_ISIN"))),
                                  security_type=gold.get((i, "instrument_type"), f.get("SECURITY_TYP")),
                                  country=gold.get((i, "country"), f.get("COUNTRY")), in_latest_load=i not in gone,
                                  providers="+".join(SHORT[p] for p in holding), disagree=differs))
    return SecuritiesListed(total=len(out), securities=out)


def _gold_view(session: Session, repo: MasterRepository, internal_id: str) -> tuple[list[str], list[GoldSectionShown]]:
    """7.37c: the providers holding the security and its gold copy by section."""
    copies = provider_values(repo, [internal_id])
    held = {p: copies[p].get(internal_id, {}) for p in PROVIDERS}
    current = repo.current_gold([internal_id])
    history: dict[str, list[GoldChange]] = {}
    for row in repo.gold_history(internal_id):
        history.setdefault(row.element_key, []).append(GoldChange(value=row.value, provider=row.provider,
                                                                  hierarchy_version=row.hierarchy_version,
                                                                  load_id=row.load_id, at=row.created_at))

    def shown(element: str, label: str) -> GoldFieldShown:
        by_provider = {p: held[p][element] for p in PROVIDERS if element in held[p]}
        row = current.get((internal_id, element))
        return GoldFieldShown(element=element, label=label, value=row.value if row else None,
                              provider=row.provider if row else None,
                              values={p: h.value for p, h in by_provider.items()}, disagree=_disagree(by_provider),
                              history=history.get(element, []))

    sections = load_sections()
    first = element_sections()
    out = []
    for s in sections["sections"]:
        fields = [shown(sections["elements"][f["mnemonic"]], f["mnemonic"]) for f in s["fields"]
                  if first[sections["elements"][f["mnemonic"]]][0] == s["section"]]
        out.append(GoldSectionShown(section=s["section"], title=s["title"], fields=fields))
    others = sorted({e for p in PROVIDERS for e in held[p]} - set(first))
    if others:
        names = {e.key: e.name for e in GlossaryRepository(session).list_current()}
        out.append(GoldSectionShown(section=OTHER[0], title=OTHER[1], fields=[shown(e, names.get(e, e)) for e in others]))
    return [p for p in PROVIDERS if held[p]], out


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
    repo = MasterRepository(session)
    decisions = [DecisionNamed(conflict_id=c.id, decision=d.decision, decided_by=d.decided_by, at=d.created_at,
                               load_id=c.load_id) for c, d in repo.decisions_naming(internal_id)]
    providers, gold = _gold_view(session, repo, internal_id)
    load_ids = {security.first_load_id, *(c.load_id for s in sections for f in s.fields for c in f.history),
                *(ev.load_id for ev in events), *(d.load_id for d in decisions),
                *(h.load_id for s in gold for f in s.fields for h in f.history)}
    loads = [LoadShown(id=i, received_at=at) for i, at in
             session.execute(select(LoadRow.id, LoadRow.received_at).where(LoadRow.id.in_(load_ids))
                             .order_by(LoadRow.received_at))]
    return SecurityShown(internal_id=internal_id, provider=security.provider, provider_id=security.provider_id,
                         feed_id=security.feed_id, feed_code=session.get(FeedRow, security.feed_id).code,
                         first_load_id=security.first_load_id,
                         in_latest_load=internal_id not in repo.gone([internal_id]),
                         sections=sections, events=events, loads=loads, decisions=decisions, providers=providers, gold=gold)
