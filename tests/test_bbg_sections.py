"""Phase 7.37a, T1: the Bloomberg section map (fixtures/masters/bbg_sections.json) is built by code from Bhupen's skeleton
(fixtures/masters/Bloomberg_SM_Feed.csv) and matches it."""

from __future__ import annotations

import csv
import json

from core.steps.master_sections import SECTIONS_FILE, SKELETON_FILE, build_sections, load_sections

IN_SCOPE = {"A": "security_xref", "B": "security_master", "C": "security_master", "D": "security_master",
            "E": "security_equity", "J": "security_issuer"}


def skeleton_rows() -> list[dict[str, str]]:
    with SKELETON_FILE.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def test_the_committed_map_is_what_the_code_builds_from_the_skeleton():
    assert json.loads(SECTIONS_FILE.read_text(encoding="utf-8")) == build_sections(SKELETON_FILE)


def test_each_in_scope_section_holds_its_skeleton_rows_in_order_and_goes_to_its_table():
    sections = load_sections()["sections"]
    assert [s["section"] for s in sections] == ["A", "B", "C", "D", "E", "J"]
    rows = skeleton_rows()
    for s in sections:
        mine = sorted((r for r in rows if r["section"] == s["section"]), key=lambda r: int(r["order"]))
        assert s["table"] == IN_SCOPE[s["section"]]
        assert s["title"] == mine[0]["section_title"]
        assert [f["mnemonic"] for f in s["fields"]] == [r["mnemonic"] for r in mine]
        assert [f["description"] for f in s["fields"]] == [r["description"] for r in mine]
    assert (len(sections[0]["fields"]), sum(len(s["fields"]) for s in sections)) == (16, 77)


def test_the_columns_are_the_69_unique_in_scope_mnemonics_in_first_seen_order():
    columns = load_sections()["columns"]
    seen: list[str] = []
    for r in skeleton_rows():
        if r["section"] in IN_SCOPE and r["mnemonic"] not in seen:
            seen.append(r["mnemonic"])
    assert columns == seen and len(columns) == 69


def test_a_mnemonic_in_two_in_scope_sections_is_one_column_listed_in_both():
    sections = load_sections()["sections"]
    where: dict[str, list[str]] = {}
    for s in sections:
        for f in s["fields"]:
            where.setdefault(f["mnemonic"], []).append(s["section"])
    assert {m: w for m, w in where.items() if len(w) > 1} == {
        "ID_BB_COMPANY": ["A", "B"], "ID_MIC_PRIM_EXCH": ["A", "C"], "EQY_PRIM_SECURITY_COMP_EXCH": ["C", "E"],
        "ID_BB_ULTIMATE_PARENT_CO": ["A", "J"], "ID_LEI": ["A", "J"], "INDUSTRY_SECTOR": ["D", "J"],
        "INDUSTRY_GROUP": ["D", "J"], "INDUSTRY_SUBGROUP": ["D", "J"]}


def test_every_column_names_the_glossary_element_it_is_read_by():
    """Mastering reads a mnemonic's value by its element key. The key is the mnemonic in lower case, except where an
    existing seed element already holds the meaning and the mock maps the column to it (owner's decision, 7.37a)."""
    from core.seed import load_seed_elements

    m = load_sections()
    assert list(m["elements"]) == m["columns"]
    assert {k: v for k, v in m["elements"].items() if v != k.lower()} == {
        "ID_ISIN": "isin", "ID_CUSIP": "cusip",
        # 7.37b, T0 (owner's decision on the 7.37a plan, section 9): the seed element of the same concept
        "ID_BB_GLOBAL": "figi", "ID_SEDOL1": "sedol", "ID_LEI": "issuer_lei", "ID_MIC_PRIM_EXCH": "exchange_mic",
        "SECURITY_TYP": "instrument_type", "MARKET_SECTOR_DES": "asset_class", "CRNCY": "currency",
        "QUOTE_CRNCY": "price_currency"}
    assert set(m["elements"].values()) <= {e["key"] for e in load_seed_elements()}


def test_sections_f_to_i_are_out_and_the_provider_id_is_the_figi():
    m = load_sections()
    assert (m["provider"], m["provider_id"]) == ("bloomberg", "ID_BB_GLOBAL")
    assert m["provider_id"] == m["columns"][0]
    out = {r["mnemonic"] for r in skeleton_rows() if r["section"] in "FGHI"} - set(m["columns"])
    assert "CPN" in out and "OPT_STRIKE_PX" in out and "FUND_TYP" in out and "DVD_EX_DT" in out
