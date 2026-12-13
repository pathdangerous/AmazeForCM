"""Phase 7.40, T4 (plan docs/plans/phase-7.40.md, assumptions 17 to 19): dependencies both ways. Runs before (successors) is saved
as a new version of each named feed's own dependencies, in one transaction, with 7.32a's checks on the whole new graph: one
refusal writes nothing. The chain is each predecessor and successor with its state for this feed's business date now.
No model call; the clock is injected."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from core.repositories.dependencies import DependencyRepository
from core.domain.load import LoadStageDraft
from core.repositories.loads import LoadRepository
from core.repositories.tables import DependencyWaitRow, FeedDependencyRow, ProposalLogEntry
from core.steps.dependencies import (DependencyCycle, NotRegistered, SelfDependency, dependencies_of, gate,
                                     set_dependencies, set_successors)
from tests.configured import certified_load, go_live
from tests.test_api_dependencies import STEWARD, client  # noqa: F401 (the fixture)
from tests.test_api_dependencies import TEAM as API_TEAM
from tests.test_dependencies import TEAM, a_feed


@pytest.fixture
def feeds(db_session):
    return [a_feed(db_session, f"syn_succ_{n}") for n in ("a", "b", "c", "d")]


def versions(session) -> int:
    return session.scalar(select(func.count()).select_from(FeedDependencyRow))


def named(session, feed) -> list:
    current = DependencyRepository(session).current(feed)
    return [] if current is None else [d.feed_id for d in current.depends_on]


def test_adding_a_successor_gives_it_a_new_version_naming_this_feed(db_session, feeds):
    a, b, c, d = feeds
    set_dependencies(db_session, feed_id=b, depends_on=[d], user=TEAM)  # B already runs after D
    before = db_session.scalar(select(func.count()).select_from(ProposalLogEntry))
    saved = set_successors(db_session, feed_id=a, runs_before=[b, c, b], user=TEAM)
    assert saved.outcome == "successors_saved"
    assert sorted((v.feed_id, v.version) for v in saved.versions) == sorted([(b, 2), (c, 1)])
    assert named(db_session, b) == [d, a] and named(db_session, c) == [a]
    assert {f.feed_id for f in dependencies_of(db_session, a).dependents} == {b, c}
    assert all(v.decided_by == "dev-backend-team" for v in saved.versions)

    count = versions(db_session)
    again = set_successors(db_session, feed_id=a, runs_before=[c, b], user=TEAM)  # unchanged: no version
    assert again.versions == [] and versions(db_session) == count
    dropped = set_successors(db_session, feed_id=a, runs_before=[c], user=TEAM)  # B removed: a version without A
    assert [(v.feed_id, v.version) for v in dropped.versions] == [(b, 3)]
    assert named(db_session, b) == [d] and named(db_session, c) == [a]
    assert db_session.scalar(select(func.count()).select_from(ProposalLogEntry)) == before  # no model call


def test_a_cycle_through_a_successor_is_refused_and_nothing_is_written(db_session, feeds):
    a, b, c, d = feeds
    set_dependencies(db_session, feed_id=a, depends_on=[c], user=TEAM)  # A runs after C
    count = versions(db_session)
    with pytest.raises(DependencyCycle) as cycle:  # C running after A closes C -> A -> C
        set_successors(db_session, feed_id=a, runs_before=[d, c], user=TEAM)
    assert cycle.value.outcome == "dependency_cycle"
    assert "syn_succ_c depends on syn_succ_a depends on syn_succ_c" in str(cycle.value)
    assert versions(db_session) == count and named(db_session, d) == []  # D not written either

    with pytest.raises(SelfDependency):
        set_successors(db_session, feed_id=a, runs_before=[b, a], user=TEAM)
    candidate = a_feed(db_session, "syn_succ_cand", registered=False)
    with pytest.raises(NotRegistered) as not_reg:
        set_successors(db_session, feed_id=a, runs_before=[b, candidate], user=TEAM)
    assert "syn_succ_cand" in str(not_reg.value)
    assert versions(db_session) == count and named(db_session, b) == []


NOW = datetime(2026, 11, 2, 7, 0, tzinfo=UTC)  # the default schedule: daily 06:30 UTC, so the business date is 2 November


def scheduled(session, feed, at, *, fail=False):
    """A scheduled load received at `at` that passed its arrival check: still running, or failed at its first stage."""
    repo = LoadRepository(session)
    load = repo.create(feed_id=feed, file_ref=f"local://raw/{feed}/s.csv", purpose="scheduled",
                       go_live_id=go_live(session, feed).id, received_at=at)
    repo.record_arrival(load.id, outcome="on_time_complete", content_sha256=None, detail={})
    if fail:
        repo.record_stages(load.id, [LoadStageDraft(stage="raw", outcome="failed_rolled_back", rows_in=1, rows_out=0, detail={},
                                                    started_at=at, finished_at=at)])
        repo.finish(load.id, status="failed_rolled_back", failed_stage="raw", failure="Synthetic.")


def test_the_chain_states_for_a_fixed_set_of_loads(db_session, feeds):
    a, b, c, d = feeds
    up1, up2, up3 = (a_feed(db_session, f"syn_succ_up{n}") for n in (1, 2, 3))
    set_dependencies(db_session, feed_id=a, depends_on=[up1, up2, up3, b], user=TEAM)  # predecessors
    set_successors(db_session, feed_id=a, runs_before=[c, d], user=TEAM)
    today = NOW - timedelta(minutes=25)
    certified_load(db_session, up1, "released", received_at=today)
    certified_load(db_session, up2, "held", received_at=today)
    certified_load(db_session, up3, "released", received_at=today - timedelta(days=1))  # yesterday's: not today's
    scheduled(db_session, b, today, fail=True)
    scheduled(db_session, c, today)
    assert gate(db_session, feed_id=d, now=NOW, by="daily job") is not None  # A has no released load: D waits

    shown = dependencies_of(db_session, a, now=NOW)
    chain = shown.chain
    assert chain.business_date.isoformat() == "2026-11-02"
    assert [(x.code, x.state) for x in chain.predecessors] == [
        ("syn_succ_b", "failed"), ("syn_succ_up1", "released"), ("syn_succ_up2", "held"), ("syn_succ_up3", "not_yet_arrived")]
    assert [(x.code, x.state) for x in chain.successors] == [("syn_succ_c", "running"), ("syn_succ_d", "waiting")]
    assert chain.predecessors[1].received_at == today and chain.predecessors[3].load_id is None
    assert db_session.scalar(select(func.count()).select_from(DependencyWaitRow)) == 1


# ---------------------------------------------------------------- the route (A17)

@pytest.mark.anyio
async def test_the_backend_team_saves_runs_before_and_the_get_shows_the_chain(client, feeds, db_session):
    a, b, _c, _d = feeds
    db_session.commit()  # a GET ends its read with a rollback; the feeds must outlive it
    url = f"/api/amaze/feeds/{a}/load-successors"
    assert (await client.post(url, json={"runs_before": [str(b)]}, headers=STEWARD)).status_code == 403
    saved = await client.post(url, json={"runs_before": [str(b)]}, headers=API_TEAM)
    assert saved.status_code == 200, saved.text
    assert saved.json()["outcome"] == "successors_saved" and [v["version"] for v in saved.json()["versions"]] == [1]
    cycle = await client.post(f"/api/amaze/feeds/{b}/load-successors", json={"runs_before": [str(a)]}, headers=API_TEAM)
    assert cycle.status_code == 422 and "cycle" in cycle.json()["detail"]
    shown = (await client.get(f"/api/amaze/feeds/{a}/load-dependencies", headers=STEWARD)).json()
    assert [(x["code"], x["state"]) for x in shown["chain"]["successors"]] == [("syn_succ_b", "not_yet_arrived")]
    assert shown["chain"]["predecessors"] == []
