"""Phase 7.37a, T3 (plan A13): the job masters a released load of the master source in a transaction of its own, after the one
that released it; whatever goes wrong there is recorded as mastering_failed, the backend team is told, and the load stays
released. On a schema of its own: what is checked is what was committed."""

from __future__ import annotations

import csv
import subprocess
import sys
from pathlib import Path

import pytest

from apps.api.jobs import DailyFetch
from core.steps.master_sections import load_sections
from core.steps.master_source import set_master_source
from ports.config import Settings
from ports.connectors import get_connector
from ports.db import get_sessionmaker
from ports.storage.local import LocalBlobStore
from tests.conftest import dev_user_for
from tests.configured import a_registered_feed, certified_load
from tests.test_commit_visibility import committed, own_schema  # noqa: F401 (own_schema is a fixture)

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "make_demo_data.py"


@pytest.fixture
def released(own_schema, tmp_path):  # noqa: F811
    subprocess.run([sys.executable, str(SCRIPT), str(tmp_path)], check=True, capture_output=True)
    elements = load_sections()["elements"]
    with (tmp_path / "SYN_BBG_Security_Master_v1.csv").open(encoding="utf-8", newline="") as f:
        rows = [{elements[m]: v for m, v in r.items()} for r in list(csv.DictReader(f))[:3]]
    with get_sessionmaker(own_schema)() as session:
        feed = a_registered_feed(session, "syn_bbg_job")
        set_master_source(session, feed_id=feed, kind="security_master", provider="bloomberg",
                          user=dev_user_for("backend_team"))
        load = certified_load(session, feed, "released", values=rows)
        session.commit()
    settings = Settings(_env_file=None)
    daily = DailyFetch(session_factory=get_sessionmaker(own_schema), blob_store=LocalBlobStore(tmp_path / "blob"),
                       connector_factory=lambda name: get_connector(name, settings),
                       backend_team=lambda: ["dev-backend-team"])
    return daily, load.id


def test_the_job_masters_a_released_load_in_its_own_transaction(own_schema, released):  # noqa: F811
    daily, load_id = released
    daily._master(load_id)
    assert committed(own_schema, "SELECT outcome, securities FROM mastering_runs WHERE load_id = :l", l=load_id) == [
        ("mastered", 3)]
    assert committed(own_schema, "SELECT count(*) FROM securities") == [(3,)]


def test_an_error_while_mastering_is_recorded_told_and_the_load_stays_released(own_schema, released, monkeypatch):  # noqa: F811
    daily, load_id = released

    def broken(*args, **kwargs):
        raise RuntimeError("the disk went away")

    monkeypatch.setattr("apps.api.jobs.master_load", broken)
    daily._master(load_id)
    assert committed(own_schema, "SELECT outcome, error FROM mastering_runs WHERE load_id = :l", l=load_id) == [
        ("mastering_failed", "RuntimeError: the disk went away")]
    assert committed(own_schema, "SELECT recipient, subject FROM notifications") == [
        ("dev-backend-team", "Mastering failed: syn_bbg_job")]
    assert committed(own_schema, "SELECT status FROM loads WHERE id = :l", l=load_id) == [("released",)]
    assert committed(own_schema, "SELECT count(*) FROM securities") == [(0,)]
