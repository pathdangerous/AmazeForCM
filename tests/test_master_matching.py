"""Phase 7.37b, T1 and T2 (plan A3 to A10): a security already in the master under any of its identifiers keeps its internal
ID; identifiers that disagree are a match conflict, held and not mastered, while the rest of the load masters. Invalid
identifiers are kept in the cross-reference marked invalid and never matched. Deterministic code, no model call."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from core.steps.mastering import Mastered
from tests.test_mastering import ELEMENTS, figi, files, master, source  # noqa: F401 (fixtures)

NEW_FIGI = "BBGXYZ123456"
NEW_FIGI_2 = "BBGXYZ654320"


def v(mnemonic: str) -> str:
    return ELEMENTS[mnemonic]


def scalar(session, sql, **params):
    return session.execute(text(sql), params).scalar_one()


def internal_of(session, row) -> str:
    return scalar(session, "SELECT internal_id FROM securities WHERE provider_id = :f", f=figi(row))


def listing(row, **changes):
    """A copy of the record with these mnemonics changed."""
    out = dict(row)
    for mnemonic, value in changes.items():
        out[v(mnemonic)] = value
    return out


@pytest.fixture
def five(db_session, source, files):  # noqa: F811
    rows = files["v1"][:5]
    master(db_session, source, rows)
    return rows


def test_the_same_figi_keeps_its_id(db_session, source, five):  # noqa: F811
    before = {figi(r): internal_of(db_session, r) for r in five}
    _, result = master(db_session, source, five)
    assert (result.new_securities, result.conflicts) == (0, 0)
    assert {figi(r): internal_of(db_session, r) for r in five} == before


def test_a_new_figi_with_the_same_isin_and_mic_keeps_the_id_and_the_new_figi_joins_the_xref(db_session, source, five):  # noqa: F811
    old = internal_of(db_session, five[0])
    _, result = master(db_session, source, [listing(five[0], ID_BB_GLOBAL=NEW_FIGI), *five[1:]])
    assert isinstance(result, Mastered) and (result.new_securities, result.conflicts, result.gone) == (0, 0, 0)
    assert scalar(db_session, "SELECT count(*) FROM securities") == 5
    figis = db_session.execute(text("SELECT value FROM security_xref WHERE internal_id = :i AND id_type = 'ID_BB_GLOBAL' "
                                    "ORDER BY created_at"), {"i": old}).scalars().all()
    assert figis == [figi(five[0]), NEW_FIGI]
    _, again = master(db_session, source, [listing(five[0], ID_BB_GLOBAL=NEW_FIGI), *five[1:]])  # found by the xref FIGI
    assert (again.new_securities, again.conflicts) == (0, 0)


def test_the_same_isin_on_another_mic_is_a_new_security(db_session, source, five):  # noqa: F811
    other_mic = "XETR" if five[0][v("ID_MIC_PRIM_EXCH")] != "XETR" else "XPAR"
    second = listing(five[0], ID_BB_GLOBAL=NEW_FIGI, ID_MIC_PRIM_EXCH=other_mic, ID_SEDOL1="B0YBKJ7", ID_SEDOL2="0263494",
                     ID_CUSIP="037833100")
    _, result = master(db_session, source, [*five, second])
    assert (result.new_securities, result.conflicts) == (1, 0)
    assert internal_of(db_session, second) != internal_of(db_session, five[0])


def test_an_isin_and_a_sedol_naming_two_securities_is_a_conflict_that_blocks_nothing_else(db_session, source, five):  # noqa: F811
    a, b = internal_of(db_session, five[0]), internal_of(db_session, five[1])
    torn = listing(five[0], ID_BB_GLOBAL=NEW_FIGI, ID_SEDOL1=five[1][v("ID_SEDOL1")], ID_CUSIP="037833100")
    load, result = master(db_session, source, [*five, torn])
    assert isinstance(result, Mastered) and (result.securities, result.new_securities, result.conflicts) == (5, 0, 1)
    row = db_session.execute(text("SELECT load_id, provider_id, options, new_allowed, pointed FROM match_conflicts")).one()
    assert (row.load_id, row.provider_id, sorted(row.options), row.new_allowed) == (load.id, NEW_FIGI, sorted([a, b]), True)
    found = {p["step"]: p["internal_ids"] for p in row.pointed}
    assert found["isin_mic"] == [a] and found["sedol1"] == [b]
    assert scalar(db_session, "SELECT count(*) FROM securities WHERE provider_id = :f", f=NEW_FIGI) == 0  # not mastered
    assert scalar(db_session, "SELECT count(*) FROM mastering_runs WHERE load_id = :l", l=load.id) == 1


def test_a_second_record_of_the_load_naming_the_same_security_is_a_conflict(db_session, source, five):  # noqa: F811
    twin = listing(five[0], ID_BB_GLOBAL=NEW_FIGI)  # same ISIN and MIC as row 0, which is in the load too
    _, result = master(db_session, source, [*five, twin])
    assert (result.securities, result.conflicts) == (5, 1)
    assert db_session.execute(text("SELECT options FROM match_conflicts")).scalar_one() == [internal_of(db_session, five[0])]


def test_the_securities_a_conflict_names_are_not_marked_gone(db_session, source, five):  # noqa: F811
    torn = listing(five[0], ID_BB_GLOBAL=NEW_FIGI, ID_SEDOL1=five[1][v("ID_SEDOL1")], ID_CUSIP="037833100")
    _, result = master(db_session, source, [torn, *five[2:]])  # rows 0 and 1 themselves are not delivered
    assert (result.conflicts, result.gone) == (1, 0)


def test_an_invalid_identifier_is_kept_marked_and_never_matched(db_session, source, files):  # noqa: F811
    bad = listing(files["v1"][0], ID_ISIN=files["v1"][0][v("ID_ISIN")][:-1] + "9")  # a wrong check digit
    if bad[v("ID_ISIN")] == files["v1"][0][v("ID_ISIN")]:
        bad = listing(files["v1"][0], ID_ISIN=files["v1"][0][v("ID_ISIN")][:-1] + "8")
    master(db_session, source, [bad])
    mark = db_session.execute(text("SELECT value, invalid_reason FROM security_xref WHERE id_type = 'ID_ISIN'")).one()
    assert mark.value == bad[v("ID_ISIN")] and "check digit" in mark.invalid_reason
    assert scalar(db_session, "SELECT count(*) FROM security_xref WHERE invalid_reason IS NOT NULL") == 1
    same_bad_isin = listing(bad, ID_BB_GLOBAL=NEW_FIGI, ID_SEDOL1="B0YBKJ7", ID_SEDOL2="0263494", ID_CUSIP="037833100")
    _, result = master(db_session, source, [bad, same_bad_isin])
    assert (result.new_securities, result.conflicts) == (1, 0)  # the invalid ISIN found nobody
