"""Phase 7.37d, T1 (plan docs/plans/phase-7.37d.md): one clock. Times are stored and compared in UTC, so "today" is the UTC
day, never the machine's local date (an IST laptop is a day ahead from 00:00 to 05:30). The clock is set to
2026-12-07 19:00 UTC, when that laptop already says 2026-12-08: the go-live's hypercare date, the feed page and Load now's
report all use 2026-12-07. A guard fails on a new bare date.today(), datetime.today(), datetime.utcnow() or zone-less
datetime.now() in core, apps/api, ports or agents."""

from __future__ import annotations

import ast
import dataclasses
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

import apps.api.demo_history as demo_history
import apps.api.jobs as jobs
import apps.api.routers.amaze as amaze_router
import core.clock
import core.steps.feed_page as feed_page_step
import core.steps.onboarding as onboarding_step
from core.repositories.go_lives import GoLiveRepository
from tests.test_api_amaze_go_live import (  # noqa: F401 (fixtures)
    DEVON, approve_rules, call, client, decide, exchange, kicks, map_the_columns,
)
from tests.test_feed_page_waits import page_of
from tests.test_jobs import daily, live, sources, subjects  # noqa: F401 (fixtures)
from tests.test_onboarding import approve, make_world, run_to

NOW = datetime(2026, 12, 7, 19, 0, tzinfo=UTC)  # 2026-12-08 00:30 in Asia/Kolkata
TODAY = date(2026, 12, 7)
ROOT = Path(__file__).resolve().parent.parent
PRODUCT = ("core", "apps/api", "ports", "agents")


class LaptopDate(date):
    """What date.today() says on the IST laptop at that instant. Only product code that still asks it is fooled."""

    @classmethod
    def today(cls):
        return cls(2026, 12, 8)


@pytest.fixture
def clock(monkeypatch):
    monkeypatch.setattr(core.clock, "now", lambda: NOW)
    for module in (jobs, amaze_router, onboarding_step, feed_page_step, demo_history):
        monkeypatch.setattr(module, "date", LaptopDate, raising=False)


def test_today_is_the_utc_day(clock):
    assert core.clock.utc_today() == TODAY
    assert demo_history.utc_today() == TODAY  # the demo history's "today" is the same helper


@pytest.mark.anyio
async def test_the_go_lives_hypercare_date_and_the_feed_page_use_the_utc_day(client, exchange, db_session, clock,  # noqa: F811
                                                                            monkeypatch):
    assert exchange.job.run() == {"syn_exchange_volumes": "fetched"}  # the file the test load reads
    await map_the_columns(client, exchange.id)
    await approve_rules(client, exchange.id)
    prepared = await call(client, "POST", f"feeds/{exchange.id}/go-live/summary", {})
    await call(client, "POST", f"feeds/{exchange.id}/pipeline-runs", {})
    await decide(client, prepared["result"]["proposal_id"], DEVON)  # the API route (amaze.py)
    live_ = GoLiveRepository(db_session).latest(exchange.id)
    assert live_.hypercare_until == TODAY + timedelta(days=10)
    # the last day of hypercare: active on 2026-12-07, though the laptop says 2026-12-08
    shown = page_of(db_session, exchange.id).go_live
    assert shown.hypercare_active
    monkeypatch.setattr(core.clock, "now", lambda: NOW + timedelta(days=10))
    assert page_of(db_session, exchange.id).go_live.hypercare_active
    monkeypatch.setattr(core.clock, "now", lambda: NOW + timedelta(days=11))
    assert not page_of(db_session, exchange.id).go_live.hypercare_active


def test_the_onboardings_go_live_uses_the_utc_day(db_session, glossary, tmp_path, clock):
    w = make_world(db_session, tmp_path)
    run_to(w, "go_live")
    approve(w)  # core/steps/onboarding.py
    assert GoLiveRepository(db_session).latest(w.feed_id).hypercare_until == TODAY + timedelta(
        days=w.ctx.settings.hypercare_days)


def test_load_nows_report_uses_the_utc_day(db_session, daily, live, clock):  # noqa: F811
    """Hypercare ends 2026-12-07 (live(hypercare_days=0) on the set clock): a load that day is reported to the owner."""
    feed, _ = live(hypercare_days=0)
    job = dataclasses.replace(daily(), operations=lambda: ["dev-operations"])
    assert job.fetch_and_load(feed.id)["load"] in ("released", "held", "loaded")
    assert subjects(db_session, "dev-data-owner") == ["Load loaded: syn_exchange_volumes"]


# ---------------------------------------------------------------- the guard


def bare_clock_reads(source: str) -> list[int]:
    """Line numbers of a call that reads the machine's local clock: date.today(), datetime.today(), datetime.utcnow(),
    or datetime.now() with no time zone."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        base = node.func.value
        owner = base.id if isinstance(base, ast.Name) else base.attr if isinstance(base, ast.Attribute) else None
        if owner not in ("date", "datetime"):
            continue
        name = node.func.attr
        if name in ("today", "utcnow") or (name == "now" and not node.args and not node.keywords):
            found.append(node.lineno)
    return found


@pytest.mark.parametrize("line", ["date.today()", "datetime.today()", "datetime.now()", "dt.date.today()",
                                  "datetime.datetime.now()", "datetime.utcnow()"])
def test_the_guard_sees_each_spelling(line):
    assert bare_clock_reads(line) == [1]


@pytest.mark.parametrize("line", ["datetime.now(UTC)", "datetime.now(tz=zone)", "core.clock.now()", "clock.now()",
                                  "self._now()", "text = 'date.today()'"])
def test_the_guard_leaves_zoned_and_other_calls_alone(line):
    assert bare_clock_reads(line) == []


def test_no_product_code_reads_the_machines_local_clock():
    offenders = {}
    for folder in PRODUCT:
        for path in sorted((ROOT / folder).rglob("*.py")):
            lines = bare_clock_reads(path.read_text(encoding="utf-8-sig"))
            if lines:
                offenders[path.relative_to(ROOT).as_posix()] = lines
    assert offenders == {}, "use core.clock.utc_today() (times are UTC)"
