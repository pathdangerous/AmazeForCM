"""Phase 7.37c, T2 (plan docs/plans/phase-7.37c.md, 7 to 13): Refinitiv as a second master source, kept as its own copy.

Bloomberg v1 is mastered first; then the Refinitiv file (the committed reference's rows, keyed by the element each column
reads) is mastered as a released load of a feed marked as the Refinitiv source. What each row should do is the manifest's.
Matching is 7.37b's with PERM_ID as step 1; Refinitiv's values go to security_source_values only; the Bloomberg tables are
not touched. Deterministic code, no model call."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from core.repositories.errors import HasDependents, MasterSourceExists
from core.steps.feed_lifecycle import delete_feed
from core.steps.master_source import set_master_source
from core.steps.mastering import Mastered, master_load
from core.steps.match_conflicts import decide_conflict
from ports.storage.local import LocalBlobStore
from tests.conftest import dev_user_for
from tests.configured import a_registered_feed, certified_load
from tests.test_demo_rft_file import ELEMENTS as RFT_ELEMENTS
from tests.test_mastering import ELEMENTS, Told, files, master, source  # noqa: F401 (fixtures)

MASTERS = Path(__file__).resolve().parent.parent / "fixtures" / "masters"
TEAM = dev_user_for("backend_team")
BLOOMBERG_TABLES = ("security_xref", "security_master", "security_equity", "security_issuer", "security_events")


def scalar(session, sql, **params):
    return session.execute(text(sql), params).scalar_one()


@pytest.fixture(scope="module")
def rft() -> tuple[list[dict], dict]:
    """The committed reference's rows by element key, and its manifest."""
    with (MASTERS / "SYN_RFT_Security_Master_v1.csv").open(encoding="utf-8", newline="") as f:
        rows = [{RFT_ELEMENTS[c]: v for c, v in r.items()} for r in csv.DictReader(f)]
    return rows, json.loads((MASTERS / "SYN_RFT_Security_Master_v1_manifest.json").read_text(encoding="utf-8"))


@pytest.fixture
def both(db_session, source, files, rft):  # noqa: F811
    """Bloomberg v1 mastered; a Refinitiv source feed. Returns (Refinitiv feed, Bloomberg table counts before)."""
    master(db_session, source, files["v1"])
    feed = a_registered_feed(db_session, "syn_rft_master")
    set_master_source(db_session, feed_id=feed, kind="security_master", provider="refinitiv", user=TEAM)
    return feed, counts(db_session)


def counts(session) -> dict[str, int]:
    return {t: scalar(session, f"SELECT count(*) FROM {t}") for t in BLOOMBERG_TABLES}


def internal_of_figi(session, figi: str) -> str:
    return scalar(session, "SELECT internal_id FROM securities WHERE provider = 'bloomberg' AND provider_id = :f", f=figi)


def internal_of_perm(session, perm: str) -> str:
    return scalar(session, "SELECT internal_id FROM security_source_values WHERE element_key = 'perm_id' "
                           "AND value #>> '{}' = :p", p=perm)


def by_isin(rows: list[dict]) -> dict[str, dict]:
    return {r["isin"]: r for r in rows}


def test_refinitiv_is_a_master_source_beside_bloomberg_and_only_one_feed_can_be(db_session, both):
    feed, _ = both
    other = a_registered_feed(db_session, "syn_rft_other")
    with pytest.raises(MasterSourceExists, match="syn_rft_master"):
        set_master_source(db_session, feed_id=other, kind="security_master", provider="refinitiv", user=TEAM)


def test_the_file_masters_as_the_manifest_says(db_session, both, rft):
    feed, _ = both
    rows, manifest = rft
    load, result = master(db_session, feed, rows)
    assert isinstance(result, Mastered)
    assert (result.securities, result.new_securities, result.conflicts, result.gone) == (99, 10, 1, 0)
    assert result.matched_by == {"isin_mic": 88, "sedol1": 1, "new": 10}
    records = by_isin(rows)
    for row in manifest["rows"]:
        if row["kind"] in ("matched", "invalid_isin_matches_by_sedol"):  # 88 + 1 keep Bloomberg's internal ID
            assert internal_of_perm(db_session, records[row["isin"]]["perm_id"]) == internal_of_figi(db_session, row["bbg_figi"])


def test_the_invalid_isin_is_kept_marked_and_the_record_matched_by_sedol(db_session, both, rft):
    feed, _ = both
    rows, manifest = rft
    master(db_session, feed, rows)
    bad = next(r for r in manifest["rows"] if r["kind"] == "invalid_isin_matches_by_sedol")
    internal = internal_of_figi(db_session, bad["bbg_figi"])
    mark = db_session.execute(text("SELECT value #>> '{}', invalid_reason FROM security_source_values "
                                   "WHERE internal_id = :i AND element_key = 'isin'"), {"i": internal}).one()
    assert mark[0] == bad["isin"] and "check digit" in mark[1]
    assert scalar(db_session, "SELECT count(*) FROM security_source_values WHERE invalid_reason IS NOT NULL") == 1


def test_the_conflict_names_both_securities_for_a_person(db_session, both, rft):
    feed, _ = both
    rows, manifest = rft
    load, _ = master(db_session, feed, rows)
    torn = next(r for r in manifest["rows"] if r["kind"] == "conflict_isin_vs_sedol")
    a, b = internal_of_figi(db_session, torn["bbg_figi"]), internal_of_figi(db_session, torn["sedol_points_to_figi"])
    row = db_session.execute(text("SELECT load_id, provider_id, options, new_allowed, pointed FROM match_conflicts")).one()
    perm = by_isin(rows)[torn["isin"]]["perm_id"]
    assert (row.load_id, row.provider_id, sorted(row.options), row.new_allowed) == (load.id, perm, sorted([a, b]), True)
    found = {p["step"]: p["internal_ids"] for p in row.pointed}
    assert found["provider_id"] == [] and found["isin_mic"] == [a] and found["sedol1"] == [b]
    assert row.pointed[0]["identifiers"] == {"PERM_ID": perm}
    assert scalar(db_session, "SELECT count(*) FROM security_source_values WHERE element_key = 'perm_id' "
                              "AND value #>> '{}' = :p", p=perm) == 0  # not mastered


def test_ten_new_internal_ids_and_the_ten_bloomberg_only_securities_untouched(db_session, both, rft):
    feed, before = both
    rows, manifest = rft
    master(db_session, feed, rows)
    new = db_session.execute(text("SELECT provider_id FROM securities WHERE provider = 'refinitiv'")).scalars().all()
    only = [r for r in rows if r["isin"] in {m["isin"] for m in manifest["rows"] if m["kind"] == "rft_only"}]
    assert sorted(new) == sorted(r["perm_id"] for r in only) and len(new) == 10
    absent = [internal_of_figi(db_session, f) for f in manifest["absent_bbg_figis"]]
    assert scalar(db_session, "SELECT count(*) FROM security_source_values WHERE internal_id = ANY(:i)", i=absent) == 0
    assert counts(db_session) == before  # Bloomberg's copy: nothing merged into it, no event


def test_every_refinitiv_value_is_stored_once_per_element(db_session, both, rft):
    feed, _ = both
    rows, manifest = rft
    master(db_session, feed, rows)
    torn = next(r for r in manifest["rows"] if r["kind"] == "conflict_isin_vs_sedol")
    mastered = [r for r in rows if r["isin"] != torn["isin"]]
    cells = sum(1 for r in mastered for v in r.values() if v not in (None, ""))
    assert scalar(db_session, "SELECT count(*) FROM security_source_values") == cells
    assert scalar(db_session, "SELECT count(*) FROM security_source_values WHERE version <> 1 OR value IS NULL") == 0
    assert scalar(db_session, "SELECT count(DISTINCT (internal_id, element_key)) FROM security_source_values") == cells


def test_the_next_refinitiv_load_is_recognised_by_perm_id_and_writes_only_changes(db_session, both, rft):
    feed, _ = both
    rows, _ = rft
    master(db_session, feed, rows)
    stored = scalar(db_session, "SELECT count(*) FROM security_source_values")
    changed = [dict(r) for r in rows]
    changed[0]["eqy_sh_out"], changed[1]["eqy_beta"] = "1.000", ""  # one value moves, one becomes blank
    _, again = master(db_session, feed, changed)
    assert (again.new_securities, again.conflicts, again.versions) == (0, 1, 2)
    assert again.matched_by == {"provider_id": 99}
    assert scalar(db_session, "SELECT count(*) FROM security_source_values") == stored + 2
    assert scalar(db_session, "SELECT count(*) FROM security_source_values WHERE version = 2 AND value IS NULL") == 1


def test_deciding_a_refinitiv_conflict_writes_refinitivs_copy_only(db_session, both, rft):
    feed, before = both
    rows, manifest = rft
    master(db_session, feed, rows)
    conflict = db_session.execute(text("SELECT id, options FROM match_conflicts")).one()
    decided = decide_conflict(db_session, conflict_id=conflict.id, decision="same_as", internal_id=conflict.options[0],
                              user=TEAM)
    assert decided.outcome == "conflict_decided" and decided.versions > 0
    assert scalar(db_session, "SELECT count(DISTINCT internal_id) FROM security_source_values WHERE element_key = 'perm_id' "
                              "AND internal_id = :i", i=conflict.options[0]) == 1
    assert counts(db_session) == before


def test_a_new_security_from_a_refinitiv_conflict_is_a_refinitiv_security(db_session, both, rft):
    feed, before = both
    rows, _ = rft
    master(db_session, feed, rows)
    conflict = db_session.execute(text("SELECT id, provider_id FROM match_conflicts")).one()
    decided = decide_conflict(db_session, conflict_id=conflict.id, decision="new_security", internal_id=None, user=TEAM)
    assert db_session.execute(text("SELECT provider, provider_id FROM securities WHERE internal_id = :i"),
                              {"i": decided.internal_id}).one() == ("refinitiv", conflict.provider_id)
    assert internal_of_perm(db_session, conflict.provider_id) == decided.internal_id
    assert counts(db_session) == before


def test_a_bloomberg_feed_whose_securities_refinitiv_names_is_not_deleted(db_session, source, both, rft, tmp_path):  # noqa: F811
    feed, _ = both
    rows, _ = rft
    master(db_session, feed, rows)
    with pytest.raises(DBAPIError, match="other feeds' master rows name"):
        with db_session.begin_nested():
            db_session.execute(text("SELECT amaze_delete_feed(:f, 'dev-operator', 'test')"), {"f": source})
    with pytest.raises(HasDependents, match="syn_rft_master"):
        delete_feed(db_session, feed_id=source, user=dev_user_for("operations"), reason="Synthetic: test.",
                    blob_store=LocalBlobStore(tmp_path), dropzone_root=None, notifier=Told())
    counts_ = db_session.execute(text("SELECT amaze_delete_feed(:f, 'dev-operator', 'test')"), {"f": feed}).scalar_one()
    assert counts_["security_source_values"] > 0 and counts_["securities"] == 10
    assert scalar(db_session, "SELECT count(*) FROM securities") == 100  # Bloomberg's stay


def test_the_guards_need_the_next_version_a_refinitiv_row_and_a_released_load(db_session, both, rft):
    feed, _ = both
    rows, _ = rft
    load, _ = master(db_session, feed, rows[:2])
    internal = scalar(db_session, "SELECT min(internal_id) FROM security_source_values")
    insert = ("INSERT INTO security_source_values (internal_id, provider, element_key, version, value, load_id, feed_id) "
              "VALUES (:i, :p, 'ric', :v, '\"X.N\"', :l, :f)")
    for match_, p, v, l in (("not the next version", "refinitiv", 3, load.id), ("ck_security_source_values_provider",
                            "bloomberg", 1, load.id)):
        with pytest.raises(DBAPIError, match=match_):
            with db_session.begin_nested():
                db_session.execute(text(insert), {"i": internal, "p": p, "v": v, "l": l, "f": feed})
    held = certified_load(db_session, feed, "held", values=rows[:2])
    with pytest.raises(DBAPIError, match="not a released load"):
        with db_session.begin_nested():
            db_session.execute(text(insert), {"i": internal, "p": "refinitiv", "v": 2, "l": held.id, "f": feed})
    for sql in ("UPDATE security_source_values SET version = version", "DELETE FROM security_source_values"):
        with pytest.raises(DBAPIError, match="refused"):
            with db_session.begin_nested():
                db_session.execute(text(sql))


def test_mastering_reads_the_provider_from_the_source(db_session, both, rft):
    feed, _ = both
    rows, manifest = rft
    matched = {m["isin"] for m in manifest["rows"] if m["kind"] == "matched"}
    load = certified_load(db_session, feed, "released", values=[r for r in rows if r["isin"] in matched][:3])
    result = master_load(db_session, load_id=load.id, notifier=Told(), backend_team=["dev-backend-team"])
    assert result.outcome == "mastered" and result.matched_by == {"isin_mic": 3}
