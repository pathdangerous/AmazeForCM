"""What the person on call needs for one Monitoring row (phase 7.40, T3; plan docs/plans/phase-7.40.md, assumptions 13 to 16).
Read only; no model call.

on_call_items(session, feed_id, as_of, breaches, held, wait)  one item per open breach; one per open held load with no open
    breach of its own (its event is 7.39's outcome event); one for an open dependency wait with no open due breach
    (upstream_delayed). Each names the event, the impact at the current level, the team to call now (on-call number, group
    email), the next step from the catalogue and the next level (when it goes, to whom). Nothing open: [].
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.domain.dependencies import OpenWait
from core.domain.sla import DUE_EVENTS, EVENT_NAMES, LADDER_OF, EventSla, SlaConfig, event_words
from core.repositories.sla import SlaRepository
from core.repositories.tables import LoadRow, SlaBreachRow, SlaConfigRow
from core.repositories.teams import TeamRepository
from core.steps.sla import Breach
from core.steps.sla_check import outcome_event

NO_TEAM = "No team is on the ladder yet."
NO_NEXT = "No further level."
NO_LADDER = "No SLA ladder for this event."
Side = Literal["receiver", "sender"]


class OnCallTeam(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    on_call: str | None
    group_email: str | None


class NextLevel(BaseModel):
    model_config = ConfigDict(frozen=True)

    level: int
    side: Side
    at: datetime | None  # breached_at + after; None while no breach is open (it goes after the SLA check opens one)
    teams: list[str]


class OnCallItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    event: str
    event_name: str
    since: datetime
    breach_id: UUID | None = None
    load_id: UUID | None = None
    level: int | None = None  # the current level sent; None before level 1
    side: Side | None = None
    impact: str | None = None
    teams: list[OnCallTeam] = []
    no_team: str | None = None  # NO_TEAM when no level is sent yet
    next_step: str
    next_level: NextLevel | None = None
    no_next: str | None = None  # NO_NEXT or NO_LADDER


class _Context:
    def __init__(self, session: Session, as_of: datetime):
        self.session, self.as_of = session, as_of
        self.steps = {e.code: e.next_step for e in SlaRepository(session).catalogue()}
        self.teams = TeamRepository(session)

    def next_step(self, event: str) -> str:
        return self.steps.get(LADDER_OF.get(event, event)) or self.steps.get(event, "")


def _ladder(config: SlaConfig | None, event: str) -> EventSla | None:
    return config.ladder_for(event) if config is not None else None


def _item(ctx: _Context, *, event: str, since: datetime, ladder: EventSla | None, breach: Breach | None = None,
          load_id: UUID | None = None) -> OnCallItem:
    sends = list(breach.sends) if breach is not None else []
    ours = [s for s in sends if s.side == "receiver"] or sends
    top = max(ours, key=lambda s: s.level, default=None)
    base = dict(event=event, event_name=EVENT_NAMES.get(event, event_words(event)), since=since,
                breach_id=breach.id if breach else None, load_id=load_id, next_step=ctx.next_step(event))
    level_rows = {}
    if ladder is not None:
        level_rows = {side: ladder.levels(side) for side in ("receiver", "sender")}
    current = None
    if top is not None and ladder is not None:
        current = next((rows for n, _a, rows in level_rows[top.side] if n == top.level), [])
        found = ctx.teams.current_of(s.team_id for s in current)
        named = sorted((found[s.team_id] for s in current if s.team_id in found), key=lambda t: (t.name.lower(), str(t.team_id)))
        impact = "; ".join(dict.fromkeys(s.impact.strip() for s in current if s.impact)) or None
        base.update(level=top.level, side=top.side, impact=impact,
                    teams=[OnCallTeam(name=t.name, on_call=t.on_call, group_email=t.group_email) for t in named])
    elif top is not None:  # a level was sent but the ladder is gone: the team as it was sent
        named = {t.team_id: t for t in top.teams}
        base.update(level=top.level, side=top.side, impact=next((t.impact for t in top.teams if t.impact), None),
                    teams=[OnCallTeam(name=t.name, on_call=t.on_call, group_email=None) for t in named.values()])
    else:
        base.update(no_team=NO_TEAM)
    if ladder is None:
        return OnCallItem(**base, no_next=NO_LADDER)
    side: Side = top.side if top is not None else ("receiver" if level_rows["receiver"] else "sender")
    after = top.level if top is not None else 0
    nxt = next(((n, a, rows) for n, a, rows in level_rows[side] if n > after), None)
    if nxt is None:
        return OnCallItem(**base, no_next=NO_NEXT)
    n, a, rows = nxt
    found = ctx.teams.current_of(s.team_id for s in rows)
    names = sorted((found[s.team_id].name for s in rows if s.team_id in found), key=str.lower)
    at = breach.breached_at + timedelta(minutes=a) if breach is not None else None
    return OnCallItem(**base, next_level=NextLevel(level=n, side=side, at=at, teams=names))


def _current_config(session: Session, feed_id: UUID, as_of: datetime) -> SlaConfig | None:
    row = session.scalars(select(SlaConfigRow.id).where(SlaConfigRow.feed_id == feed_id, SlaConfigRow.created_at <= as_of)
                          .order_by(SlaConfigRow.version.desc()).limit(1)).first()
    return SlaRepository(session).get(row) if row is not None else None


def on_call_items(session: Session, feed_id: UUID, *, as_of: datetime, breaches: Sequence[Breach], held: Sequence[UUID],
                  wait: OpenWait | None) -> list[OnCallItem]:
    if not breaches and not held and wait is None:
        return []
    ctx = _Context(session, as_of)
    items: list[OnCallItem] = []
    config_of = dict(session.execute(select(SlaBreachRow.id, SlaBreachRow.sla_config_id)
                                     .where(SlaBreachRow.id.in_([b.id for b in breaches]))).all()) if breaches else {}
    configs = SlaRepository(session)
    for b in breaches:
        config = configs.get(config_of[b.id]) if config_of.get(b.id) else None
        items.append(_item(ctx, event=b.event, since=b.breached_at, ladder=_ladder(config, b.event), breach=b,
                           load_id=b.load_id))
    current = _current_config(session, feed_id, as_of) if held or wait is not None else None
    covered = {b.load_id for b in breaches if b.load_id is not None}
    loads = session.scalars(select(LoadRow).where(LoadRow.id.in_([i for i in held if i not in covered]))
                            .order_by(LoadRow.received_at, LoadRow.id)) if held else []
    for load in loads:
        load_id = load.id
        event = outcome_event(session, load) or "load_failed"
        items.append(_item(ctx, event=event, since=load.finished_at or load.received_at, ladder=_ladder(current, event),
                           load_id=load_id))
    if wait is not None and not any(b.event in DUE_EVENTS for b in breaches):
        items.append(_item(ctx, event="upstream_delayed", since=wait.at, ladder=_ladder(current, "upstream_delayed")))
    return items
