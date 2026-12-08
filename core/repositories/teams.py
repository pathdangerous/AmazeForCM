"""TeamRepository: teams, one row per version (phase 7.39, migration 0059). Append-only; the database checks the version, the
group email, the members. Repositories flush but never commit; the caller owns the transaction. Two edits of one team at once:
the second insert of the same version fails on the unique key (a 409 by the API's transaction)."""

from __future__ import annotations

from collections.abc import Iterable
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.domain.teams import Team, TeamInput
from core.repositories.tables import TeamRow


class TeamRepository:
    def __init__(self, session: Session):
        self._session = session

    def add_version(self, *, team: TeamInput, decided_by: str, team_id: UUID | None = None) -> Team:
        """A new team (team_id None: version 1) or the next version of one."""
        latest = self.current(team_id) if team_id is not None else None
        row = TeamRow(team_id=team_id or uuid4(), version=(latest.version if latest else 0) + 1, decided_by=decided_by,
                      **team.model_dump())
        self._session.add(row)
        self._session.flush()
        self._session.refresh(row)  # created_at is the database's clock
        return Team.model_validate(row)

    def current(self, team_id: UUID) -> Team | None:
        row = self._session.scalars(select(TeamRow).where(TeamRow.team_id == team_id)
                                    .order_by(TeamRow.version.desc()).limit(1)).first()
        return None if row is None else Team.model_validate(row)

    def version(self, team_id: UUID, version: int) -> Team | None:
        row = self._session.scalars(select(TeamRow).where(TeamRow.team_id == team_id, TeamRow.version == version)).first()
        return None if row is None else Team.model_validate(row)

    def list_current(self) -> list[Team]:
        """The latest version of every team, by name."""
        latest = (select(TeamRow.team_id, func.max(TeamRow.version).label("version")).group_by(TeamRow.team_id).subquery())
        rows = self._session.scalars(select(TeamRow).join(
            latest, (TeamRow.team_id == latest.c.team_id) & (TeamRow.version == latest.c.version))).all()
        return sorted((Team.model_validate(r) for r in rows), key=lambda t: (t.name.lower(), str(t.team_id)))

    def current_of(self, team_ids: Iterable[UUID]) -> dict[UUID, Team]:
        wanted = set(team_ids)
        return {t.team_id: t for t in self.list_current() if t.team_id in wanted} if wanted else {}
