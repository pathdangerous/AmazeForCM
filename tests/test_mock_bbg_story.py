"""Phase 7.42, T5 (plan assumption A12): what the mock provider learns for the story on Bhupen's security master.

rule_builder: "A, B and C are all V" is one value condition per element, combined with "all". exception_fix: a group of
currency elements whose pattern has a code with its last letter in lower case (USd) is waived; the other groups of the story
are referred to the provider. query_builder: a value of any column, the longest first; one word that starts exactly one
listed value ("NASDAQ" for "NASDAQ GS"); a "with ..." phrase after the colon is read as a filter, and named when nothing maps it.
"""

from __future__ import annotations

from ports.llm.mock_rules import exception_fix, glossary_builder, query_builder, rule_builder


def element(key: str, name: str, definition: str) -> dict:
    return {"key": key, "name": name, "definition": definition, "data_type": "string", "unit": None, "values": []}


ELEMENTS = [element("currency", "Currency", "Currency the security is priced in."),
            element("price_currency", "Price currency", "Currency the security is quoted in on the exchange."),
            element("settle_crncy", "SETTLE_CRNCY", "Currency used to settle trades."),
            element("ticker", "Ticker", "Exchange trading symbol of the security.")]


def test_three_currencies_all_usd_is_one_condition_each():
    out = rule_builder({"request": "currency, quote currency and settlement currency are all USD", "elements": ELEMENTS,
                        "references": []})
    assert out["notes"] == []
    assert out["spec"]["combine"] == "all"
    assert [(c["column"], c["op"], c["value"]) for c in out["spec"]["conditions"]] == [
        ("currency", "=", "USD"), ("price_currency", "=", "USD"), ("settle_crncy", "=", "USD")]
    assert out["rule_key"] == "currency_price_currency_settle_crncy_all_usd"


def test_all_v_with_a_column_nothing_names_is_not_mapped():
    out = rule_builder({"request": "currency and colour are all USD", "elements": ELEMENTS, "references": []})
    assert out["spec"]["conditions"] == [] and out["notes"] == ['Could not map: "currency and colour are all USD"']


def group(key: str, pattern: str, elements: list[str], n: int) -> dict:
    return {"group_key": key, "rule_key": key, "description": None, "sql": None, "elements": elements, "pattern": pattern,
            "exceptions": n, "source_fields": {}, "transformations": {}, "samples": [], "rejected_before": []}


def test_the_usd_minor_unit_is_waived_and_the_other_groups_referred():
    fixes = exception_fix({"groups": [
        group("usd", "A | Aa | A", ["currency", "price_currency", "settle_crncy"], 24),  # value_pattern's shape of USd
        group("dup", "A A Aa", ["parsekyable_des"], 4),
        group("figi", "A9A9A", ["figi"], 2),
        group("usd_upper", "A | A | A", ["currency", "price_currency", "settle_crncy"], 1)]})["fixes"]
    assert [(f["group_key"], f["action"]) for f in fixes] == [("usd", "waive"), ("dup", "refer"), ("figi", "refer"),
                                                              ("usd_upper", "refer")]


def column(key: str, label: str, values: list[str]) -> dict:
    return {"key": key, "label": label, "definition": f"{label}.", "data_type": "string", "unit": None, "values": values}


COLUMNS = [column("ticker", "Ticker", []), column("name", "NAME", []), column("isin", "ISIN", []),
           column("industry_sector", "INDUSTRY_SECTOR", ["Technology", "Financial"]),
           column("primary_exchange_name", "PRIMARY_EXCHANGE_NAME", ["NASDAQ GS", "New York", "OTC US"]),
           column("gics_sector_name", "GICS_SECTOR_NAME", ["Financials", "Information Technology"]),
           column("gics_industry_name", "GICS_INDUSTRY_NAME", [])]


def test_the_story_request_filters_sector_and_exchange_and_names_the_market_cap():
    out = query_builder({"request": "Information Technology companies on NASDAQ: ticker, name, ISIN and GICS industry, "
                                    "with a market cap above 100 billion", "columns": COLUMNS})
    assert out["spec"]["columns"] == ["ticker", "name", "isin", "gics_industry_name"]
    assert [(f["column"], f["op"], f["value"]) for f in out["spec"]["filters"]] == [
        ("gics_sector_name", "=", "Information Technology"), ("primary_exchange_name", "=", "NASDAQ GS")]
    assert out["notes"] == ['Could not map: "a market cap above 100 billion"']


def test_a_word_that_starts_two_values_is_not_a_value():
    columns = [*COLUMNS, column("venue", "Venue", ["NASDAQ CM"])]
    out = query_builder({"request": "Stocks on NASDAQ: ticker", "columns": columns})
    assert out["spec"]["filters"] == [] and out["notes"] == ['Could not map: "on NASDAQ"']


def test_the_share_class_figi_of_version_2_is_its_own_element_not_an_alias_of_figi():
    # v2's new column reads like figi (its alias id_bb_global), but ID_BB_GLOBAL already maps to figi: an alias would make
    # the steward's mapping of the new column refused
    out = glossary_builder({"source_name": "Bloomberg security master", "source_domain": "security_master",
                            "domains": ["security_master"], "columns": [{
                                "name": "ID_BB_GLOBAL_SHARE_CLASS_LEVEL", "type": "VARCHAR", "candidates": [{
                                    "key": "figi", "name": "FIGI", "aliases": ["id_bb_global"], "score": 0.67,
                                    "from_hint": False, "type_fits": True}]}]})
    answer = out["answers"][0]
    assert answer["same_as"] is None
    assert (answer["new_element"]["key"], answer["new_element"]["data_type"], answer["new_element"]["domain"]) == (
        "share_class_figi", "string", "security_master")
