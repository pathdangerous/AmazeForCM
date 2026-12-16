"""The enterprise glossary seed (fixtures/glossary/enterprise_glossary.json) and core.seed.

The 33 original elements are synthetic (rule 6, void since 2026-11-22, is still checked on them): identifier type names
such as isin, cusip, sedol and figi are allowed; real identifier values, vendor names and vendor field codes are not.
Phase 7.37a adds one element per in-scope Bloomberg mnemonic of fixtures/masters/bbg_sections.json (key = the mnemonic in
lower case, the skeleton's description as definition): real vendor field names, so they are outside that check. Five
mnemonics are read by an existing seed element (the section map's `elements`): ticker, country_of_risk and issuer_name
(the same key), ID_ISIN by isin and ID_CUSIP by cusip (owner's decision: their aliases isin_id and cusip_id score 1.0, so a
new element would tie). issuer_name gave its alias `issuer` to the new element `issuer` (owner's decision; the bond feed's
ISSUER column now maps to it).
Phase 7.37b, T0 (owner's decision): eight more mnemonics are read by the seed element of the same concept, through an alias
(the mnemonic in lower case), and their 7.37a elements are gone: 56 Bloomberg elements, 89 in all.
Phase 7.37c, T1 (plan docs/plans/phase-7.37c.md, 1 to 3): the Refinitiv file's columns read the Bloomberg file's element of
the same concept; nine of them through a new alias on a Bloomberg element (the column in lower case; the only aliases a
Bloomberg element has), and five Refinitiv-only fields have elements of their own: 94 in all.
"""

import json
import re

import pytest

from core.domain.glossary import GlossaryElementDraft
from core.repositories.glossary import GlossaryRepository
from core.seed import SEED_FILE, load_seed_elements, seed_glossary
from core.steps.master_sections import load_sections

SECURITY_MASTER = {
    "instrument_id", "isin", "cusip", "sedol", "figi", "instrument_name", "asset_class", "instrument_type",
    "issuer_name", "issuer_lei", "currency", "country_of_risk", "exchange_mic", "ticker", "issue_date",
    "maturity_date", "coupon_rate", "lot_size", "instrument_status",
}
PRICING = {
    "price_date", "close_price", "open_price", "high_price", "low_price", "bid_price", "ask_price",
    "mid_price", "volume", "price_currency", "price_source", "price_type", "accrued_interest",
    "yield_to_maturity",
}
ORIGINAL = SECURITY_MASTER | PRICING
BLOOMBERG = set(load_sections()["elements"].values()) - ORIGINAL
# 7.37c, T1: the Refinitiv column each Bloomberg element also reads (an alias), and the Refinitiv-only elements
RFT_ALIASES = {"cntry_of_incorporation": "country_of_inc", "gics_sector_name": "gics_sector", "eqy_sh_out": "shares_outstanding",
               "eqy_free_float_pct": "free_float_pct", "eqy_dvd_yld_ind": "dividend_yield", "eqy_beta": "beta",
               "name": "common_name", "long_comp_name": "org_name", "country": "exchange_country"}
REFINITIV = {"ric": "string", "perm_id": "integer", "issuer_perm_id": "integer", "trbc_economic_sector": "string",
             "trbc_industry": "string"}
# 7.37b, T0: the seed element each of these mnemonics is read by, through the mnemonic as an alias
ALIASED = {"ID_BB_GLOBAL": "figi", "ID_SEDOL1": "sedol", "ID_LEI": "issuer_lei", "ID_MIC_PRIM_EXCH": "exchange_mic",
           "SECURITY_TYP": "instrument_type", "MARKET_SECTOR_DES": "asset_class", "CRNCY": "currency",
           "QUOTE_CRNCY": "price_currency"}
NOT_STRING = {
    "id_bb_company": "integer", "id_bb_sec_num_src": "integer", "id_common": "integer", "id_bb_parent_co": "integer",
    "id_bb_ultimate_parent_co": "integer", "market_sector": "integer", "eqy_split_dt": "date",
    **{k: "decimal" for k in ("eqy_sh_out", "eqy_free_float_pct", "eqy_sh_out_real", "eqy_prim_shares_out",
                              "eqy_dvd_yld_ind", "eqy_dvd_yld_12m", "eqy_beta", "eqy_split_ratio", "voting_rights",
                              "par_amt", "market_cap", "cur_mkt_cap")},
}

# ---- 1. the file is valid


def test_the_33_original_elements_plus_one_per_new_bloomberg_mnemonic():
    elements = load_seed_elements()
    assert (len(ORIGINAL), len(BLOOMBERG), len(REFINITIV), len(elements)) == (33, 56, 5, 94)
    assert {"isin", "cusip", "ticker", "country_of_risk", "issuer_name", *ALIASED.values()} == set(
        load_sections()["elements"].values()) & ORIGINAL
    assert not {m.lower() for m in ALIASED} & {e["key"] for e in elements}  # their 7.37a elements are gone
    by_domain = {}
    for e in elements:
        by_domain.setdefault(e["domain"], set()).add(e["key"])
    assert by_domain == {"security_master": SECURITY_MASTER | BLOOMBERG | set(REFINITIV), "pricing": PRICING}
    assert [e["key"] for e in elements[:33]] == [e["key"] for e in elements if e["key"] in ORIGINAL]
    assert [e["key"] for e in elements[-5:]] == list(REFINITIV)  # 7.37c: last
    assert {e["key"]: e["data_type"] for e in elements[-5:]} == REFINITIV


def test_every_element_is_a_valid_draft_with_aliases():
    for element in load_seed_elements():
        draft = GlossaryElementDraft(**element)
        if draft.key == "issuer_name":  # 7.37a: `issuer` moved to the Bloomberg element
            assert draft.aliases == ["issuer_legal_name"]
        elif draft.key in ORIGINAL:
            mnemonic = [m.lower() for m, key in ALIASED.items() if key == draft.key]  # 7.37b: last, after the original
            assert draft.aliases[len(draft.aliases) - len(mnemonic):] == mnemonic, draft.key
            assert 2 <= len(draft.aliases) - len(mnemonic) <= 3, draft.key
        else:  # an alias could tie another feed's column: only the Refinitiv column of the same concept (7.37c)
            assert draft.aliases == ([RFT_ALIASES[draft.key]] if draft.key in RFT_ALIASES else []), draft.key


def test_each_bloomberg_element_is_its_mnemonic_with_the_skeletons_description_and_a_type():
    first: dict[str, str] = {}
    for s in load_sections()["sections"]:
        for f in s["fields"]:
            first.setdefault(f["mnemonic"].lower(), f["description"])
    by_key = {e["key"]: e for e in load_seed_elements()}
    for key in BLOOMBERG:
        e = by_key[key]
        assert (e["name"], e["definition"]) == (key.upper(), first[key]), key
        assert e["data_type"] == NOT_STRING.get(key, "string"), key
    assert by_key["issuer"]["definition"] == "Issuer name"


# ---- 2. no key or alias twice across the whole glossary


def test_no_key_or_alias_appears_twice_ignoring_case():
    names = [n.lower() for e in load_seed_elements() for n in [e["key"], *e["aliases"]]]
    duplicates = sorted({n for n in names if names.count(n) > 1})
    assert duplicates == []


# ---- 3. no real data

IDENTIFIER_VALUE_SHAPES = {
    "ISIN": r"\b[A-Z]{2}[A-Z0-9]{9}[0-9]\b",
    "CUSIP": r"\b[0-9]{3}[A-Z0-9]{5}[0-9]\b",
    "SEDOL": r"\b[0-9B-DF-HJ-NP-TV-Z]{6}[0-9]\b",
    "FIGI": r"\bBBG[A-Z0-9]{9}\b",
    "LEI": r"\b[A-Z0-9]{18}[0-9]{2}\b",
    "any long code with letters and digits": r"\b(?=[A-Z0-9]*[0-9])(?=[A-Z0-9]*[A-Z])[A-Z0-9]{7,}\b",
}
VENDOR_FIELD_CODE_SHAPES = {
    "UPPER_SNAKE field mnemonic": r"\b[A-Z]{2,}_[A-Z0-9_]+\b",
    "dotted field code": r"\b[A-Z]{2,}\.[A-Z][A-Za-z]+\b",
}
VENDOR_NAMES = r"\b(Bloomberg|Refinitiv|Reuters|FactSet|Markit|Morningstar|Telekurs|Moody'?s|Fitch|LSEG|ICE|S&P|RIC)\b"


def find_real_data(text: str) -> list[str]:
    found = [label for label, shape in {**IDENTIFIER_VALUE_SHAPES, **VENDOR_FIELD_CODE_SHAPES}.items()
             if re.search(shape, text)]
    if re.search(VENDOR_NAMES, text):
        found.append("vendor name")
    return found


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


BBG_FIXTURES = SEED_FILE.parent.parent / "bbg"  # phase 7.42, T6: Bhupen's real files, which these checks never read
SCANNED = [SEED_FILE]  # the files the "no real data" check below reads


def outside_bbg(scanned: list, own: object) -> list[str]:
    """Phase 7.42, T6: every scanned file that is not under its own fixture folder, or is under fixtures/bbg."""
    return [str(p) for p in scanned
            if not p.resolve().is_relative_to(own.resolve()) or p.resolve().is_relative_to(BBG_FIXTURES.resolve())]


def test_the_check_reads_only_the_glossary_fixture_folder():
    assert outside_bbg(SCANNED, SEED_FILE.parent) == []


def test_the_original_elements_have_no_real_identifier_values_vendor_names_or_field_codes():
    raw = [e for e in json.loads(SEED_FILE.read_text(encoding="utf-8"))["elements"] if e["key"] in ORIGINAL]
    offending = {s: find_real_data(s) for s in _strings(raw) if find_real_data(s)}
    assert offending == {}


def test_identifier_type_names_are_allowed():
    keys = {e["key"] for e in load_seed_elements()}
    assert {"isin", "cusip", "sedol", "figi", "issuer_lei", "exchange_mic"} <= keys
    for name in ("isin", "cusip", "sedol", "figi", "ISIN", "CUSIP", "SEDOL", "FIGI", "LEI", "MIC"):
        assert find_real_data(name) == [], name


@pytest.mark.parametrize(
    "shaped",  # made-up strings with the shape of real data; none is a real identifier or field
    ["XX0000000000", "000AAAAA0", "BBG000000000", "0000AAAAAAAAAAAAAA00", "AB_CDEF", "XY.Close", "Fitch"],
)
def test_the_detector_flags_identifier_and_field_code_shapes(shaped):
    assert find_real_data(f"example {shaped} here")


# ---- phase 2: phrases for term matching (decisions 12 and 13)


def _seed_phrases():
    from core.steps.matching import build_phrases

    return build_phrases(GlossaryElementDraft(**e) for e in load_seed_elements())


def test_no_phrase_belongs_to_two_elements():
    """A key, name or alias shared by two elements would be shown as two unticked candidates."""
    assert _seed_phrases().clashes() == {}


def test_no_domain_phrase_is_an_element_phrase():
    assert _seed_phrases().domain_clashes() == []


# ---- 4. seeding


def test_seeding_twice_inserts_94_then_0(db_session):
    assert seed_glossary(db_session) == (94, 0)
    assert seed_glossary(db_session) == (0, 94)
    repo = GlossaryRepository(db_session)
    assert repo.domains() == [("pricing", 14), ("security_master", 80)]
    assert all(e.version == 1 and e.created_by == "seed" for e in repo.list_current())
