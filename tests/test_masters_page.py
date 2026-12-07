"""Phase 7.37a, T4 (plan A19): the Masters page's answers, read only. The list (internal ID, name, ticker, ISIN, type, country,
in the latest load) with a search; the detail of one security by Bhupen's sections: A as the cross-reference, then B, C, D, E
and J, each field with its value, the load it came from and its history. No model call, no write."""

from __future__ import annotations

import pytest

from core.repositories.errors import SecurityNotFound
from core.steps.master_sections import load_sections
from core.steps.masters_page import security_detail, securities_list
from tests.test_mastering import ELEMENTS, figi, files, master, source  # noqa: F401 (fixtures)

A_FIELDS = [f["mnemonic"] for f in load_sections()["sections"][0]["fields"]]


def value(row, mnemonic):
    return row[ELEMENTS[mnemonic]]


@pytest.fixture
def two_loads(db_session, source, files):  # noqa: F811
    one, _ = master(db_session, source, files["v1"])
    two, _ = master(db_session, source, files["v2"])
    return one, two


def test_the_list_shows_each_security_with_its_main_fields(db_session, source, files):  # noqa: F811
    master(db_session, source, files["v1"])
    listed = securities_list(db_session, q=None)
    assert listed.outcome == "securities_listed" and listed.total == 100 == len(listed.securities)
    assert [s.internal_id for s in listed.securities] == sorted(s.internal_id for s in listed.securities)
    row = files["v1"][0]
    first = next(s for s in listed.securities if s.provider_id == figi(row))
    assert (first.name, first.ticker, first.isin, first.security_type, first.country, first.in_latest_load) == (
        value(row, "NAME"), value(row, "TICKER"), value(row, "ID_ISIN"), value(row, "SECURITY_TYP"),
        value(row, "COUNTRY"), True)


def test_the_search_finds_by_internal_id_name_ticker_or_any_identifier(db_session, source, files):  # noqa: F811
    master(db_session, source, files["v1"])
    row = files["v1"][3]
    some = securities_list(db_session, q=None).securities[0].internal_id
    for q in (value(row, "TICKER").lower(), value(row, "ID_ISIN"), value(row, "ID_CUSIP"), value(row, "ID_SEDOL1"),
              value(row, "NAME")[:12].lower()):
        found = securities_list(db_session, q=q).securities
        assert figi(row) in {s.provider_id for s in found}, q
    assert [s.internal_id for s in securities_list(db_session, q=some).securities] == [some]
    nothing = securities_list(db_session, q="no such security")
    assert (nothing.outcome, nothing.total, nothing.securities) == ("securities_listed", 0, [])


def test_after_v2_the_list_shows_who_is_gone_and_the_new_name(db_session, two_loads, files):  # noqa: F811
    listed = {s.provider_id: s for s in securities_list(db_session, q=None).securities}
    gone = {figi(r) for r in files["v1"]} - {figi(r) for r in files["v2"]}
    assert len(listed) == 103 and {f for f, s in listed.items() if not s.in_latest_load} == gone
    renamed = [r for r in files["v2"] if value(r, "NAME").endswith(" GROUP")]
    assert listed[figi(renamed[0])].name == value(renamed[0], "NAME")


def test_the_detail_is_laid_out_by_section_with_each_fields_load_and_history(db_session, two_loads, files):  # noqa: F811
    one, two = two_loads
    new = next(r for r in files["v2"] if value(r, "NAME").endswith(" GROUP"))
    old = next(r for r in files["v1"] if figi(r) == figi(new))
    internal = next(s.internal_id for s in securities_list(db_session, q=figi(new)).securities)
    shown = security_detail(db_session, internal)
    assert shown.outcome == "security_shown" and (shown.internal_id, shown.provider_id, shown.in_latest_load) == (
        internal, figi(new), True)
    assert [s.section for s in shown.sections] == ["A", "B", "C", "D", "E", "J"]
    xref = shown.sections[0]
    assert xref.title == "Security identification fields" and [f.mnemonic for f in xref.fields] == A_FIELDS
    isin = next(f for f in xref.fields if f.mnemonic == "ID_ISIN")
    assert (isin.value, isin.load_id, len(isin.history)) == (value(old, "ID_ISIN"), one.id, 1)
    name = next(f for f in shown.sections[1].fields if f.mnemonic == "NAME")
    assert (name.value, name.load_id) == (value(new, "NAME"), two.id)
    assert [(h.version, h.load_id, h.value) for h in name.history] == [(1, one.id, value(old, "NAME")),
                                                                        (2, two.id, value(new, "NAME"))]
    ticker = next(f for f in shown.sections[1].fields if f.mnemonic == "TICKER")
    assert (ticker.load_id, len(ticker.history)) == (one.id, 1)  # unchanged: still the first load's
    lei = next(f for f in shown.sections[5].fields if f.mnemonic == "ID_LEI")  # a mnemonic of A and J: in both
    assert lei.value == value(new, "ID_LEI") and shown.sections[5].table == "security_issuer"
    assert {load.id for load in shown.loads} == {one.id, two.id}


def test_a_gone_security_shows_its_event(db_session, two_loads, files):  # noqa: F811
    _, two = two_loads
    gone = next(figi(r) for r in files["v1"] if figi(r) not in {figi(x) for x in files["v2"]})
    internal = next(s.internal_id for s in securities_list(db_session, q=gone).securities)
    shown = security_detail(db_session, internal)
    assert shown.in_latest_load is False
    assert [(e.event, e.load_id) for e in shown.events] == [("not_in_latest_load", two.id)]


def test_an_unknown_security_is_not_found(db_session):
    with pytest.raises(SecurityNotFound):
        security_detail(db_session, "AMZ999999")
