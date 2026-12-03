"""Phase 7.31, T2 (plan docs/plans/phase-7.31.md, assumption 18): Scheduler.schedule_every, and the sla_check job registered at
start-up only while SLA_CHECK_ENABLED is true."""

from __future__ import annotations

import threading

import pytest

from ports.config import Settings
from ports.scheduler.azure_functions import AzureFunctionsScheduler
from ports.scheduler.local import LocalScheduler


@pytest.fixture
def scheduler():
    s = LocalScheduler()
    yield s
    s.shutdown()


def test_schedule_every_runs_the_function_on_an_interval_and_run_now_runs_it_at_once(scheduler):
    calls = []
    scheduler.schedule_every("tick", lambda: calls.append(1), minutes=5)
    scheduler.start()
    job = scheduler._scheduler.get_job("tick")
    assert job.trigger.interval.total_seconds() == 300
    scheduler.run_now("tick")
    assert calls == [1]
    assert scheduler.list_jobs() == []  # list_jobs() stays the daily jobs


def test_the_same_id_replaces_the_interval_job(scheduler):
    scheduler.schedule_every("tick", lambda: None, minutes=5)
    scheduler.schedule_every("tick", lambda: None, minutes=2)
    assert scheduler._scheduler.get_job("tick").trigger.interval.total_seconds() == 120


def test_minutes_must_be_at_least_1(scheduler):
    with pytest.raises(ValueError):
        scheduler.schedule_every("tick", lambda: None, minutes=0)


def test_the_azure_stub_is_not_implemented():
    with pytest.raises(NotImplementedError):
        AzureFunctionsScheduler(env_file=None).schedule_every("tick", lambda: None, minutes=5)


def test_the_settings_default_to_a_check_every_5_minutes(monkeypatch):
    monkeypatch.delenv("SLA_CHECK_ENABLED", raising=False)  # tests/conftest.py sets it to false
    settings = Settings(_env_file=None)
    assert (settings.sla_check_enabled, settings.sla_tick_minutes) == (True, 5)


@pytest.mark.anyio
@pytest.mark.parametrize("enabled", [True, False])
async def test_the_check_is_registered_at_start_up_only_when_enabled(monkeypatch, enabled):
    from apps.api import main
    from apps.api.jobs import SLA_CHECK_JOB_ID
    from tests.conftest import running_app

    monkeypatch.setattr(main, "get_settings", lambda: Settings(sla_check_enabled=enabled, sla_tick_minutes=7,
                                                               daily_job_enabled=False))
    async with running_app():
        job = main.app.state.scheduler._scheduler.get_job(SLA_CHECK_JOB_ID)
        assert (job is not None) is enabled
        if enabled:
            assert job.trigger.interval.total_seconds() == 7 * 60


def test_the_tests_run_with_the_check_off():
    """No test's API runs the check on the database the .env names (tests/conftest.py sets SLA_CHECK_ENABLED=false)."""
    from ports.config import get_settings

    assert get_settings().sla_check_enabled is False
    assert threading.current_thread() is not None
