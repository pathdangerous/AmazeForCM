"""Phase 7.37a, T3 (plan docs/plans/phase-7.37a.md, A6 to A15): mastering a released load of the Bloomberg security master
source. Deterministic code, no model call. The records are the demo files' rows (scripts/make_demo_data.py), keyed by the
element the section map names for each mnemonic, in released scheduled loads made the way the database allows."""

from __future__ import annotations

import csv
import re
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from core.repositories.loads import LoadRepository
from core.steps.master_sections import load_sections, table_fields
from core.steps.master_source import set_master_source
from core.steps.mastering import (
    AlreadyMastered,
    Mastered,
    MasteringFailed,
    NotAMasterSource,
    NotReleased,
    master_load,
)
from tests.conftest import dev_user_for
from tests.configured import a_registered_feed, certified_load

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "make_demo_data.py"
TEAM = dev_user_for("backend_team")
SECTIONS = load_sections()
ELEMENTS = SECTIONS["elements"]
A = next(s for s in SECTIONS["sections"] if s["section"] == "A")
A_FIELDS = [f["mnemonic"] for f in A["fields"]]


class Told:
    """A notifier that keeps what it was asked to send."""

    name = "test"

    def __init__(self):
        self.sent: list[tuple[str, str, str]] = []

    def notify(self, *, recipient: str, subject: str, body: str, link: str | None = None) -> str:
        self.sent.append((recipient, subject, body))
        return "n"


@pytest.fixture(scope="module")
def files(tmp_path_factory) -> dict[str, list[dict]]:
    out = tmp_path_factory.mktemp("demo")
    subprocess.run([sys.executable, str(SCRIPT), str(out)], check=True, capture_output=True)
    rows = {}
    for v in ("v1", "v2"):
        with (out / f"SYN_BBG_Security_Master_{v}.csv").open(encoding="utf-8", newline="") as f:
            rows[v] = [{ELEMENTS[m]: value for m, value in r.items()} for r in csv.DictReader(f)]
    return rows


@pytest.fixture
def source(db_session):
    feed = a_registered_feed(db_session, "syn_bbg_master")
    set_master_source(db_session, feed_id=feed, kind="security_master", provider="bloomberg", user=TEAM)
    return feed


def master(session, feed, rows, status="released", told=None):
    load = certified_load(session, feed, status, values=rows)
    return load, master_load(session, load_id=load.id, notifier=told or Told(), backend_team=["dev-backend-team"])


def scalar(session, sql, **params):
    return session.execute(text(sql), params).scalar_one()


def figi(row):
    return row[ELEMENTS["ID_BB_GLOBAL"]]


# ---------------------------------------------------------------- the first load


def test_v1_issues_one_internal_id_per_security_and_its_cross_reference(db_session, source, files):
    load, result = master(db_session, source, files["v1"])
    assert isinstance(result, Mastered) and result.outcome == "mastered"
    assert (result.securities, result.new_securities, result.versions, result.gone, result.skipped_rows) == (100, 100, 300, 0, 0)
    ids = db_session.execute(text("SELECT internal_id, provider, provider_id FROM securities ORDER BY internal_id")).all()
    assert len(ids) == 100 and all(re.fullmatch(r"AMZ\d{6}", i) for i, _, _ in ids)
    assert {p for _, p, _ in ids} == {"bloomberg"} and {f for _, _, f in ids} == {figi(r) for r in files["v1"]}
    assert scalar(db_session, "SELECT count(*) FROM security_xref") == 100 * len(A_FIELDS)
    one = files["v1"][7]
    internal = scalar(db_session, "SELECT internal_id FROM securities WHERE provider_id = :f", f=figi(one))
    xref = dict(db_session.execute(text("SELECT id_type, value FROM security_xref WHERE internal_id = :i"), {"i": internal}).all())
    assert xref == {m: str(one[ELEMENTS[m]]) for m in A_FIELDS}  # ID_ISIN and ID_CUSIP by their Bloomberg names
    for table in ("security_master", "security_equity", "security_issuer"):
        version, fields, load_id = db_session.execute(
            text(f"SELECT version, fields, load_id FROM {table} WHERE internal_id = :i"), {"i": internal}).one()
        assert (version, load_id) == (1, load.id)
        assert fields == {m: one[ELEMENTS[m]] for m in table_fields(table)}
    run = db_session.execute(text("SELECT outcome, securities, new_securities, versions, gone, skipped_rows, error "
                                  "FROM mastering_runs WHERE load_id = :l"), {"l": load.id}).one()
    assert tuple(run) == ("mastered", 100, 100, 300, 0, 0, None)


# ---------------------------------------------------------------- the next load


def test_v2_keeps_every_figi_adds_three_marks_two_and_versions_only_what_changed(db_session, source, files):
    master(db_session, source, files["v1"])
    before = dict(db_session.execute(text("SELECT provider_id, internal_id FROM securities")).all())
    load, result = master(db_session, source, files["v2"])
    assert (result.securities, result.new_securities, result.versions, result.gone) == (101, 3, 2 + 3 + 1 + 3 * 3, 2)
    after = dict(db_session.execute(text("SELECT provider_id, internal_id FROM securities")).all())
    assert {f: after[f] for f in before} == before  # the same FIGI keeps its internal ID
    new = set(after) - set(before)
    assert new == {figi(r) for r in files["v2"]} - set(before) and len(new) == 3
    gone = set(before) - {figi(r) for r in files["v2"]}
    events = db_session.execute(text("SELECT s.provider_id, e.event, e.load_id FROM security_events e "
                                     "JOIN securities s ON s.internal_id = e.internal_id")).all()
    assert sorted(events) == sorted((f, "not_in_latest_load", load.id) for f in gone)
    changed = {t: db_session.execute(text(f"SELECT s.provider_id FROM {t} x JOIN securities s USING (internal_id) "
                                          "WHERE x.version = 2")).scalars().all()
               for t in ("security_master", "security_equity", "security_issuer")}
    assert (len(changed["security_master"]), len(changed["security_equity"]), len(changed["security_issuer"])) == (2, 3, 1)
    assert set(changed["security_issuer"]) <= set(changed["security_master"])  # the sector: in D and J
    assert scalar(db_session, "SELECT count(*) FROM security_xref WHERE load_id = :l", l=load.id) == 3 * len(A_FIELDS)
    assert scalar(db_session, "SELECT count(*) FROM security_master") == 100 + 3 + 2  # nothing deleted


def test_a_security_that_comes_back_is_in_the_latest_load_again(db_session, source, files):
    master(db_session, source, files["v1"])
    master(db_session, source, files["v2"])
    load, result = master(db_session, source, files["v1"])
    assert (result.new_securities, result.gone) == (0, 3)  # v2's three new ones are gone; v1's two are back
    back = db_session.execute(text("SELECT count(*) FROM security_events WHERE event = 'in_latest_load' AND load_id = :l"),
                              {"l": load.id}).scalar_one()
    assert back == 2


# ---------------------------------------------------------------- what is not mastered


def test_a_held_load_is_not_mastered(db_session, source, files):
    load, result = master(db_session, source, files["v1"], status="held")
    assert isinstance(result, NotReleased) and (result.outcome, result.status) == ("not_released", "held")
    assert scalar(db_session, "SELECT count(*) FROM securities") == 0
    assert scalar(db_session, "SELECT count(*) FROM mastering_runs") == 0


def test_a_feed_that_is_not_the_source_is_not_mastered(db_session, files):
    feed = a_registered_feed(db_session, "syn_bbg_other")
    load, result = master(db_session, feed, files["v1"][:5])
    assert isinstance(result, NotAMasterSource) and result.outcome == "not_a_master_source"
    assert scalar(db_session, "SELECT count(*) FROM mastering_runs") == 0


def test_mastering_twice_on_one_load_is_refused(db_session, source, files):
    load, _ = master(db_session, source, files["v1"][:5])
    again = master_load(db_session, load_id=load.id, notifier=Told(), backend_team=["dev-backend-team"])
    assert isinstance(again, AlreadyMastered) and again.outcome == "already_mastered"
    with pytest.raises(DBAPIError, match="uq_mastering_runs_load_id"):
        with db_session.begin_nested():
            db_session.execute(text("INSERT INTO mastering_runs (load_id, feed_id, outcome) VALUES (:l, :f, 'mastered')"),
                               {"l": load.id, "f": source})


def test_a_failure_is_recorded_the_team_is_told_and_the_load_stays_released(db_session, source, files):
    rows = files["v1"][:5] + [dict(files["v1"][0])]  # the same FIGI twice
    told = Told()
    load, result = master(db_session, source, rows, told=told)
    assert isinstance(result, MasteringFailed) and figi(rows[0]) in result.error
    assert db_session.execute(text("SELECT outcome, error FROM mastering_runs WHERE load_id = :l"), {"l": load.id}).one() == (
        "mastering_failed", result.error)
    assert scalar(db_session, "SELECT count(*) FROM securities") == 0  # nothing half-written
    assert LoadRepository(db_session).get(load.id).status == "released"
    assert [(r, s) for r, s, _ in told.sent] == [("dev-backend-team", "Mastering failed: syn_bbg_master")]


def test_a_row_without_the_provider_id_is_skipped_and_counted(db_session, source, files):
    rows = [dict(r) for r in files["v1"][:4]]
    rows[2][ELEMENTS["ID_BB_GLOBAL"]] = None
    _, result = master(db_session, source, rows)
    assert (result.securities, result.skipped_rows) == (3, 1)


# ---------------------------------------------------------------- the database (migration 0055)


def test_the_migrations_field_lists_are_the_section_maps():
    """0055 holds its own copy of each table's mnemonics (a later map never changes an old migration); today they agree."""
    import importlib.util

    path = next((Path(__file__).resolve().parent.parent / "migrations" / "versions").glob("0055_*.py"))
    spec = importlib.util.spec_from_file_location("m0055", path)
    m0055 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m0055)
    assert list(m0055.XREF_FIELDS) == A_FIELDS
    assert {t: list(f) for t, f in m0055.FIELDS.items()} == {t: table_fields(t) for t in m0055.FIELDS}


def test_a_failed_run_needs_its_error_and_a_mastered_run_none(db_session, source, files):
    load = certified_load(db_session, source, "released", values=files["v1"][:1])
    insert = "INSERT INTO mastering_runs (load_id, feed_id, outcome, error) VALUES (:l, :f, :o, :e)"
    for outcome, error in (("mastering_failed", None), ("mastering_failed", "  "), ("mastered", "x")):
        refused(db_session, "ck_mastering_runs_outcome", insert, l=load.id, f=source, o=outcome, e=error)


@pytest.fixture
def mastered(db_session, source, files):
    load, _ = master(db_session, source, files["v1"][:2])
    internal = scalar(db_session, "SELECT min(internal_id) FROM securities")
    return load, internal


@pytest.mark.parametrize("table", ["securities", "security_xref", "security_master", "security_equity", "security_issuer",
                                   "security_events", "mastering_runs", "feed_master_sources"])
def test_every_master_table_is_append_only(db_session, source, mastered, table):
    load, internal = mastered
    if table == "security_events":  # one load writes no event: write one, so UPDATE and DELETE have a row to refuse
        db_session.execute(text("INSERT INTO security_events (internal_id, event, load_id, feed_id) "
                                "VALUES (:i, 'not_in_latest_load', :l, :f)"), {"i": internal, "l": load.id, "f": source})
    for sql in (f"UPDATE {table} SET created_at = created_at", f"DELETE FROM {table}", f"TRUNCATE {table} CASCADE"):
        with pytest.raises(DBAPIError, match="refused"):
            with db_session.begin_nested():
                db_session.execute(text(sql))


def refused(session, match_, sql, **values):
    with pytest.raises(DBAPIError, match=match_):
        with session.begin_nested():
            session.execute(text(sql), values)


def test_the_guards_need_the_next_version_the_tables_fields_and_a_released_load(db_session, source, mastered, files):
    load, internal = mastered
    insert = ("INSERT INTO security_equity (internal_id, version, fields, load_id, feed_id) "
              "VALUES (:i, :v, CAST(:f AS jsonb), :l, :feed)")
    refused(db_session, "not the next version", insert, i=internal, v=3, f='{"MARKET_CAP": 1}', l=load.id, feed=source)
    refused(db_session, "not a field of security_equity", insert, i=internal, v=2, f='{"NAME": "X"}', l=load.id, feed=source)
    held = certified_load(db_session, source, "held", values=files["v1"][:2])
    refused(db_session, "not a released load", insert, i=internal, v=2, f='{"MARKET_CAP": 1}', l=held.id, feed=source)
    refused(db_session, "not a section A field", "INSERT INTO security_xref (internal_id, id_type, value, provider, load_id, "
            "feed_id) VALUES (:i, 'NAME', 'X', 'bloomberg', :l, :feed)", i=internal, l=load.id, feed=source)
    other = a_registered_feed(db_session, "syn_bbg_not_source")
    loaded = certified_load(db_session, other, "released", values=files["v1"][:1])
    refused(db_session, "not the current master source", "INSERT INTO mastering_runs (load_id, feed_id, outcome) "
            "VALUES (:l, :feed, 'mastered')", l=loaded.id, feed=other)
    db_session.execute(text(insert), {"i": internal, "v": 2, "f": '{"MARKET_CAP": 1}', "l": load.id, "feed": source})


def test_deleting_the_feed_deletes_its_master(db_session, source, mastered):
    counts = db_session.execute(text("SELECT amaze_delete_feed(:f, 'dev-operator', 'test')"), {"f": source}).scalar_one()
    assert (counts["securities"], counts["security_xref"], counts["mastering_runs"], counts["feed_master_sources"]) == (
        2, 2 * len(A_FIELDS), 1, 1)
    for table in ("securities", "security_xref", "security_master", "security_equity", "security_issuer", "mastering_runs"):
        assert scalar(db_session, f"SELECT count(*) FROM {table}") == 0, table
    assert scalar(db_session, "SELECT count(*) FROM feeds WHERE code = 'syn_bbg_master'") == 0
