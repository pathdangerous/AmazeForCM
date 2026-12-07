"""Phase 7.37c, T4 (plan docs/plans/phase-7.37c.md, 18 to 22): the gold copy, one per security, built field by field from the
hierarchy. Bloomberg v1 and the Refinitiv file are mastered (as in tests/test_rft_mastering.py); each mastering run
recomputes the gold copy of the securities it mastered, a new hierarchy version that of every security. A gold row is
written only when the gold value changes or its provider no longer holds it, and always names one provider's stored value.
Deterministic code, no model call."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from core.seed import seed_glossary
from core.steps.gold_copy import recompute_gold
from core.steps.gold_rules import set_gold_rules
from core.steps.master_sections import load_sections
from tests.test_mastering import files, master, source  # noqa: F401 (fixtures)
from tests.test_rft_mastering import TEAM, both, internal_of_figi, rft  # noqa: F401 (fixtures)

DEFAULT = ["bloomberg", "refinitiv"]
INITIAL = {"eqy_sh_out": ["refinitiv", "bloomberg"], "eqy_free_float_pct": ["refinitiv", "bloomberg"]}


@pytest.fixture
def mastered(db_session, both, rft):  # noqa: F811
    """Both providers mastered; the glossary seeded (the hierarchy's elements are glossary elements)."""
    seed_glossary(db_session)
    feed, _ = both
    rows, manifest = rft
    _, result = master(db_session, feed, rows)
    return result, manifest


def gold(session, internal_id: str, element: str):
    return session.execute(text("SELECT value, provider FROM security_gold WHERE internal_id = :i AND element_key = :e "
                                "ORDER BY created_at DESC LIMIT 1"), {"i": internal_id, "e": element}).one()


def rft_value(session, internal_id: str, element: str):
    return session.execute(text("SELECT value FROM security_source_values WHERE internal_id = :i AND element_key = :e "
                                "ORDER BY version DESC LIMIT 1"), {"i": internal_id, "e": element}).scalar_one_or_none()


def noted(manifest, note: str) -> list[dict]:
    return [r for r in manifest["rows"] if note in r["notes"]]


def test_each_mastering_run_writes_the_gold_copy_of_what_it_mastered(db_session, mastered):
    result, _ = mastered
    assert result.gold > 0
    assert db_session.execute(text("SELECT count(*) FROM security_gold g JOIN security_source_values v ON "
                                   "v.internal_id = g.internal_id AND v.element_key = g.element_key AND v.load_id = g.load_id "
                                   "WHERE g.provider = 'refinitiv'")).scalar_one() > 0


def test_shares_outstanding_differs_so_the_gold_value_is_refinitivs(db_session, mastered):
    _, manifest = mastered
    rows = noted(manifest, "shares_outstanding_differs")
    assert len(rows) == 30
    for row in rows:
        internal = internal_of_figi(db_session, row["bbg_figi"])
        assert tuple(gold(db_session, internal, "eqy_sh_out")) == (rft_value(db_session, internal, "eqy_sh_out"), "refinitiv")


def test_gics_sector_differs_so_bloombergs_wins_and_refinitivs_stays_visible(db_session, mastered, files):  # noqa: F811
    _, manifest = mastered
    rows = noted(manifest, "gics_sector_differs")
    assert len(rows) == 5
    bloomberg = {r["figi"]: r["gics_sector_name"] for r in files["v1"]}
    for row in rows:
        internal = internal_of_figi(db_session, row["bbg_figi"])
        assert tuple(gold(db_session, internal, "gics_sector_name")) == (bloomberg[row["bbg_figi"]], "bloomberg")
        assert rft_value(db_session, internal, "gics_sector_name") not in (None, bloomberg[row["bbg_figi"]])


def test_a_blank_value_falls_through_to_the_next_provider(db_session, mastered, files):  # noqa: F811
    _, manifest = mastered
    set_gold_rules(db_session, default_order=DEFAULT, overrides={**INITIAL, "eqy_dvd_yld_ind": ["refinitiv", "bloomberg"]},
                   user=TEAM)
    blank = noted(manifest, "dividend_yield_blank")
    assert len(blank) == 6
    bloomberg = {r["figi"]: r["eqy_dvd_yld_ind"] for r in files["v1"]}
    for row in blank:
        internal = internal_of_figi(db_session, row["bbg_figi"])
        assert tuple(gold(db_session, internal, "eqy_dvd_yld_ind")) == (bloomberg[row["bbg_figi"]], "bloomberg")
    other = next(r for r in noted(manifest, "dividend_yield_differs") if "dividend_yield_blank" not in r["notes"])
    internal = internal_of_figi(db_session, other["bbg_figi"])
    assert gold(db_session, internal, "eqy_dvd_yld_ind").provider == "refinitiv"


def test_bloomberg_first_for_shares_gives_new_versions_only_where_shares_differ(db_session, mastered):
    _, manifest = mastered
    before = db_session.execute(text("SELECT count(*) FROM security_gold")).scalar_one()
    saved = set_gold_rules(db_session, default_order=DEFAULT,
                           overrides={**INITIAL, "eqy_sh_out": ["bloomberg", "refinitiv"]}, user=TEAM)
    assert saved.gold == 30
    assert db_session.execute(text("SELECT count(*) FROM security_gold")).scalar_one() == before + 30
    for row in noted(manifest, "shares_outstanding_differs"):
        internal = internal_of_figi(db_session, row["bbg_figi"])
        history = db_session.execute(text("SELECT provider, hierarchy_version FROM security_gold WHERE internal_id = :i "
                                          "AND element_key = 'eqy_sh_out' ORDER BY created_at"), {"i": internal}).all()
        # Bloomberg's load alone, then Refinitiv's (the override), then the new hierarchy
        assert history == [("bloomberg", 1), ("refinitiv", 1), ("bloomberg", 2)]
        assert Decimal(gold(db_session, internal, "eqy_sh_out").value) != Decimal(rft_value(db_session, internal, "eqy_sh_out"))


def test_a_refinitiv_only_field_is_in_the_gold_copy_from_refinitiv(db_session, mastered):
    _, manifest = mastered
    internal = internal_of_figi(db_session, manifest["rows"][0]["bbg_figi"])
    assert tuple(gold(db_session, internal, "ric")) == (rft_value(db_session, internal, "ric"), "refinitiv")


def test_a_security_held_by_one_provider_takes_its_values(db_session, mastered):
    _, manifest = mastered
    bloomberg_only = [internal_of_figi(db_session, f) for f in manifest["absent_bbg_figis"]]
    refinitiv_only = db_session.execute(text("SELECT internal_id FROM securities WHERE provider = 'refinitiv'")).scalars().all()
    providers = dict(db_session.execute(text(
        "SELECT internal_id, array_agg(DISTINCT provider) FROM security_gold GROUP BY internal_id")).all())
    assert all(providers[i] == ["bloomberg"] for i in bloomberg_only)
    assert all(providers[i] == ["refinitiv"] for i in refinitiv_only) and len(refinitiv_only) == 10


def test_every_gold_row_is_one_providers_stored_value(db_session, mastered):
    sections = load_sections()
    by_element: dict[str, list[tuple[str, str]]] = {}
    for s in sections["sections"]:
        for f in s["fields"]:
            by_element.setdefault(sections["elements"][f["mnemonic"]], []).append((s["table"], f["mnemonic"]))
    untraced = []
    for g in db_session.execute(text("SELECT internal_id, element_key, value, provider, load_id FROM security_gold")).all():
        if g.provider == "refinitiv":
            found = db_session.execute(text(
                "SELECT count(*) FROM security_source_values WHERE internal_id = :i AND element_key = :e AND load_id = :l "
                "AND value = CAST(:v AS jsonb)"), {"i": g.internal_id, "e": g.element_key, "l": g.load_id,
                                                  "v": _json(g.value)}).scalar_one()
        else:
            found = 0
            for table, mnemonic in by_element[g.element_key]:
                sql = ("SELECT count(*) FROM security_xref WHERE internal_id = :i AND id_type = :m AND load_id = :l "
                       "AND to_jsonb(value) = CAST(:v AS jsonb)") if table == "security_xref" else (
                       f"SELECT count(*) FROM {table} WHERE internal_id = :i AND load_id = :l AND fields -> :m = CAST(:v AS jsonb)")
                found += db_session.execute(text(sql), {"i": g.internal_id, "m": mnemonic, "l": g.load_id,
                                                        "v": _json(g.value)}).scalar_one()
        if not found:
            untraced.append(tuple(g))
    assert untraced == []


def _json(value) -> str:
    import json

    return json.dumps(value)


def test_recomputing_twice_writes_nothing(db_session, mastered):
    assert recompute_gold(db_session) == 0
    assert recompute_gold(db_session) == 0


def test_gold_rows_are_append_only_and_hold_a_value_of_a_known_provider(db_session, mastered):
    row = db_session.execute(text("SELECT internal_id, load_id, feed_id FROM security_gold LIMIT 1")).one()
    insert = ("INSERT INTO security_gold (internal_id, element_key, value, provider, hierarchy_version, load_id, feed_id) "
              "VALUES (:i, 'ric', CAST(:v AS jsonb), :p, 1, :l, :f)")
    for match_, value, provider in (("ck_security_gold_value", "null", "refinitiv"),
                                    ("ck_security_gold_provider", '"X.N"', "factset")):
        with pytest.raises(DBAPIError, match=match_):
            with db_session.begin_nested():
                db_session.execute(text(insert), {"i": row.internal_id, "v": value, "p": provider, "l": row.load_id,
                                                  "f": row.feed_id})
    for sql in ("UPDATE security_gold SET provider = provider", "DELETE FROM security_gold"):
        with pytest.raises(DBAPIError, match="refused"):
            with db_session.begin_nested():
                db_session.execute(text(sql))
