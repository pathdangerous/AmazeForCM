"""Phase 7.35, T2 (plan docs/plans/phase-7.35.md): with a file-name pattern the drop folder takes the matching file with the
latest date in its name (then the newest on disk); other files are ignored, never moved or deleted. The date is the fetch's
as-of date, stored with it and shown on the feed page's Loads. Every reader of the folder uses the same rule: the fetch (the
daily job, Load now and 7.32a's retried waits all fetch through fetch_plan()) and the arrived-but-not-loaded check (the feed
page's "!" and the 7.31 SLA check). No model call."""

from __future__ import annotations

import os
from datetime import date, timedelta

import pytest

from core.repositories.feeds import FeedRepository
from core.repositories.source_fetches import SourceFetchRepository
from core.steps.feed_page import feed_page, stored_file_check, stored_file_waiting
from core.steps.file_pattern import set_file_pattern
from ports.config import Settings
from ports.connectors.base import SourceUnavailable
from ports.connectors.catalogue import SourceCatalogue
from ports.connectors.dropzone import DropzoneConnector
from tests.conftest import dev_user_for
from tests.test_jobs import GOOD, daily, drop, drop_job, dropzone, live, live_upload, loads_of, sources  # noqa: F401 (fixtures)

pytestmark = pytest.mark.anyio

TEAM = dev_user_for("backend_team")
ISO = "BBG_SEC_MASTER_{yyyy}{MM}{dd}.csv"
DMY = "BBG security master {dd}-{MM}-{yyyy}.csv"


def put(root, name, data=b"a\n1\n", mtime=1_700_000_000, feed="prices"):
    folder = root / feed
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(data)
    os.utime(folder / name, (mtime, mtime))


# ---------------------------------------------------------------- the connector


def test_the_later_date_is_taken_even_when_older_on_disk(tmp_path):
    put(tmp_path, "BBG security master 03-12-2026.csv", b"a\n3\n", mtime=1_700_000_000)
    put(tmp_path, "BBG security master 02-12-2026.csv", b"a\n2\n", mtime=1_700_000_900)  # written later, an earlier date
    fetched = DropzoneConnector(tmp_path).fetch("dropzone/prices", pattern=DMY)
    assert (fetched.filename, fetched.content, fetched.as_of_date) == ("BBG security master 03-12-2026.csv", b"a\n3\n",
                                                                        date(2026, 12, 3))


def test_a_non_matching_newer_file_is_ignored_and_left_in_place(tmp_path):
    put(tmp_path, "BBG_SEC_MASTER_20261202.csv", mtime=1_700_000_000)
    put(tmp_path, "BBG_SEC_MASTER_20261299.csv", mtime=1_700_000_900)  # no real date
    put(tmp_path, "notes.csv", mtime=1_700_009_000)
    fetched = DropzoneConnector(tmp_path).fetch("dropzone/prices", pattern=ISO)
    assert (fetched.filename, fetched.as_of_date) == ("BBG_SEC_MASTER_20261202.csv", date(2026, 12, 2))
    assert sorted(p.name for p in (tmp_path / "prices").iterdir()) == [
        "BBG_SEC_MASTER_20261202.csv", "BBG_SEC_MASTER_20261299.csv", "notes.csv"]
    assert DropzoneConnector(tmp_path).fetch("dropzone/prices").filename == "notes.csv"  # no pattern: as before


def test_one_date_twice_goes_to_the_newer_file_on_disk(tmp_path):
    put(tmp_path, "BBG_SEC_MASTER_20261202.csv", b"a\n1\n", mtime=1_700_000_000)
    put(tmp_path, "bbg_sec_master_20261202.CSV", b"a\n2\n", mtime=1_700_000_900)
    assert DropzoneConnector(tmp_path).fetch("dropzone/prices", pattern=ISO).content == b"a\n2\n"


def test_with_no_matching_file_the_source_is_down_as_today(tmp_path):
    put(tmp_path, "notes.csv")
    with pytest.raises(SourceUnavailable, match="no file in the drop folder matches"):
        DropzoneConnector(tmp_path).fetch("dropzone/prices", pattern=ISO)
    with pytest.raises(SourceUnavailable, match="no file in the drop folder"):
        DropzoneConnector(tmp_path).fetch("dropzone/missing", pattern=ISO)


# ---------------------------------------------------------------- the daily job: as-of date stored and shown


def page_of(session, feed_id):
    settings = Settings(_env_file=None)
    return feed_page(session, FeedRepository(session).get(feed_id),
                     SourceCatalogue.load(settings.source_catalogue, settings.allowed_source_hosts()))


def test_the_job_takes_the_dated_file_and_stores_its_as_of_date(db_session, drop_job, live_upload, dropzone):
    feed = live_upload()
    set_file_pattern(db_session, feed_id=feed.id, pattern=ISO, user=TEAM)
    db_session.commit()
    drop(dropzone, "BBG_SEC_MASTER_20261203.csv", GOOD, 1_700_000_000)
    drop(dropzone, "BBG_SEC_MASTER_20261202.csv", b"instr_id,trade_date\nx,y\n", 1_700_000_500)  # older date, broken
    drop(dropzone, "other.csv", b"instr_id,trade_date\nx,y\n", 1_700_000_900)  # newest on disk, not matching
    assert drop_job.run() == {"upload_vol": "fetched"}
    fetch = SourceFetchRepository(db_session).latest_fetched(feed.id)
    assert fetch.blob_ref.endswith("/BBG_SEC_MASTER_20261203.csv") and fetch.as_of_date == date(2026, 12, 3)
    (scheduled, _test) = loads_of(db_session, feed)  # newest first: the go-live test load has no fetch
    assert (scheduled.purpose, scheduled.status) == ("scheduled", "released")
    assert page_of(db_session, feed.id).loads[0].as_of_date == date(2026, 12, 3)


def test_with_no_matching_file_the_job_says_source_down(db_session, drop_job, live_upload, dropzone):
    feed = live_upload()
    set_file_pattern(db_session, feed_id=feed.id, pattern=ISO, user=TEAM)
    db_session.commit()
    drop(dropzone, "other.csv", GOOD, 1_700_000_900)
    assert drop_job.run() == {"upload_vol": "source_down"}
    assert SourceFetchRepository(db_session).latest(feed.id).as_of_date is None


def test_without_a_pattern_there_is_no_as_of_date(db_session, drop_job, live_upload, dropzone):
    feed = live_upload()
    drop(dropzone, "BBG_SEC_MASTER_20261203.csv", GOOD, 1_700_000_000)
    assert drop_job.run() == {"upload_vol": "fetched"}
    assert SourceFetchRepository(db_session).latest_fetched(feed.id).as_of_date is None


# ---------------------------------------------------------------- arrived but not loaded (the "!" and the SLA check)


def test_the_arrived_check_ignores_a_file_that_does_not_match(db_session, tmp_path):
    root = tmp_path / "drop"
    feed = FeedRepository(db_session).create_candidate(code="syn_pattern_wait", name="Pattern wait", source_code="syn_pattern_wait",
                                                       connector="dropzone", source_ref="dropzone/syn_pattern_wait")
    set_file_pattern(db_session, feed_id=feed.id, pattern=ISO, user=TEAM)
    SourceFetchRepository(db_session).record(feed_id=feed.id, outcome="source_down", detail="no file")  # not the upload's only fetch
    fetched = SourceFetchRepository(db_session).record(feed_id=feed.id, outcome="fetched", blob_ref="raw/a.csv", size_bytes=5)
    later = int((fetched.created_at + timedelta(seconds=5)).timestamp())
    put(root, "notes.csv", mtime=later, feed=feed.code)
    assert stored_file_waiting(root, stored_file_check(db_session, feed)) is False  # newer, but not the feed's file
    put(root, "BBG_SEC_MASTER_20261204.csv", mtime=later, feed=feed.code)
    assert stored_file_waiting(root, stored_file_check(db_session, feed)) is True
