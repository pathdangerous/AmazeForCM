"""The rule templates offered to the RuleRecommenderAgent (phase 6 plan, assumption 7; phase 5 note 3)."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from core.engine.curate import Found, curated_sql
from core.engine.sandbox import Sandbox, check_rule_sql
from core.intake.canonical import canonical_csv
from core.intake.xlsx_reader import read_xlsx_bytes
from core.steps.rule_candidates import element_offers, feed_offers


def keys(offers):
    return [o.rule_key for o in offers]


@pytest.mark.parametrize(("key", "data_type", "expected"), [
    ("instrument_id", "string", ["instrument_id_present"]),
    ("price_date", "date", ["price_date_present"]),
    ("volume", "integer", ["volume_not_negative", "volume_in_whole_lots"]),
    ("lot_size", "integer", ["lot_size_not_negative"]),  # whole lots is for the traded volume only
    ("close_price", "decimal", ["close_price_not_negative"]),
    ("created_at", "datetime", ["created_at_present", "created_at_not_in_future"]),
    ("is_active", "boolean", []),
])
def test_an_element_is_offered_the_templates_that_fit_its_type(key, data_type, expected):
    assert keys(element_offers(key, data_type)) == expected


def test_at_most_five_templates_per_element():
    from core.domain.rules import MAX_TEMPLATES

    assert all(len(element_offers(k, t)) <= MAX_TEMPLATES for k in ("volume", "x") for t in
               ("string", "integer", "decimal", "date", "datetime", "boolean"))


def test_one_row_per_key_uses_the_first_identifier_and_the_price_date():
    (offer,) = feed_offers(["volume", "price_date", "isin", "instrument_id"])
    assert (offer.rule_key, offer.element_keys) == ("one_row_per_instrument_id_and_price_date",
                                                    ["instrument_id", "price_date"])
    assert keys(feed_offers(["isin", "close_price"])) == ["one_row_per_isin"]
    assert feed_offers(["volume", "price_date"]) == []


def test_every_offered_sql_is_a_plain_select_that_returns_the_rows_that_break_it():
    elements = {"instrument_id": "string", "price_date": "date", "volume": "integer", "close_price": "decimal",
                "created_at": "datetime"}
    offers = [o for k, t in elements.items() for o in element_offers(k, t)] + feed_offers(list(elements))
    connection = duckdb.connect(":memory:")
    connection.execute('CREATE TABLE curated AS SELECT * FROM (VALUES (1, \'a\', DATE \'2026-01-01\', 100, 1.5, '
                       "TIMESTAMP '2026-01-01 00:00:00'), (2, NULL, NULL, -5, -1.0, TIMESTAMP '2999-01-01 00:00:00'), "
                       "(3, 'a', DATE '2026-01-01', 150, 2.0, NULL)) t(_row, instrument_id, price_date, volume, "
                       "close_price, created_at)")
    flagged = {}
    for offer in offers:
        check_rule_sql(offer.sql)
        flagged[offer.rule_key] = sorted(r[0] for r in connection.execute(offer.sql).fetchall())
    assert flagged["instrument_id_present"] == [2] and flagged["price_date_present"] == [2]
    assert flagged["volume_not_negative"] == [2] and flagged["close_price_not_negative"] == [2]
    assert flagged["volume_in_whole_lots"] == [2, 3]
    assert flagged["created_at_present"] == [3] and flagged["created_at_not_in_future"] == [2]
    assert flagged["one_row_per_instrument_id_and_price_date"] == [1, 3]  # rows 1 and 3 share a key


# ---------------------------------------------------------------- phase 7.42, T2 (plan assumptions A4 to A6)


@pytest.mark.parametrize(("key", "length"), [("figi", 12), ("isin", 12), ("cusip", 9), ("sedol", 7), ("issuer_lei", 20)])
def test_an_identifier_of_known_length_is_offered_fixed_length(key, length):
    offer = next(o for o in element_offers(key, "string") if o.template == "fixed_length")
    assert offer.rule_key == f"{key}_fixed_length" and f"{length} characters" in offer.description
    connection = duckdb.connect(":memory:")
    connection.execute(f'CREATE TABLE curated AS SELECT * FROM (VALUES (1, \'{"x" * length}\'), (2, NULL), '
                       f'(3, \'{"x" * (length - 1)}\')) t(_row, "{key}")')
    check_rule_sql(offer.sql)
    assert sorted(r[0] for r in connection.execute(offer.sql).fetchall()) == [3]  # a blank passes


def test_present_only_for_a_complete_column_and_unknown_keeps_it():
    assert keys(element_offers("isin", "string", complete=False)) == ["isin_fixed_length"]
    assert keys(element_offers("isin", "string", complete=True)) == ["isin_present", "isin_fixed_length"]
    assert keys(element_offers("ticker", "string")) == ["ticker_present"]


@pytest.mark.parametrize("key", ["id_bb_company", "id_bb_parent_co", "market_sector", "perm_id", "instrument_id"])
def test_no_not_negative_on_an_identifier_or_code_element(key):
    assert [o.template for o in element_offers(key, "integer")] == []


def test_one_row_per_each_mapped_security_identifier_blanks_excluded():
    offers = feed_offers(["ticker", "figi", "id_bb_unique", "isin", "cusip", "parsekyable_des", "sedol"])
    assert keys(offers) == ["one_row_per_figi", "one_row_per_id_bb_unique", "one_row_per_isin", "one_row_per_cusip",
                            "one_row_per_parsekyable_des", "one_identifier"]  # 7.42b: isin and cusip are both mapped
    isin = offers[2]
    assert (isin.template, isin.element_keys) == ("one_row_per", ["isin"])
    connection = duckdb.connect(":memory:")
    connection.execute("CREATE TABLE curated AS SELECT * FROM (VALUES (1, 'A'), (2, NULL), (3, NULL), (4, 'A'), (5, 'B'))"
                       " t(_row, isin)")
    check_rule_sql(isin.sql)
    assert sorted(r[0] for r in connection.execute(isin.sql).fetchall()) == [1, 4]


def test_a_price_feed_keeps_one_row_per_identifier_and_date():
    assert keys(feed_offers(["isin", "price_date", "close_price"])) == ["one_row_per_isin_and_price_date"]


# ---------------------------------------------------------------- phase 7.42b, T1: a row with no ISIN, CUSIP or CINS


def _one_identifier(element_keys):
    return [o for o in feed_offers(element_keys) if o.template == "one_identifier"]


def test_one_identifier_over_the_three_when_a_feed_maps_them():
    (offer,) = _one_identifier(["figi", "isin", "cusip", "id_cins"])
    assert (offer.rule_key, offer.element_keys) == ("one_identifier", ["isin", "cusip", "id_cins"])
    assert offer.description == "Every row has an ISIN, a CUSIP or a CINS."
    assert offer.sql == ('SELECT _row FROM curated WHERE ("isin" IS NULL OR trim("isin") = \'\') '
                         'AND ("cusip" IS NULL OR trim("cusip") = \'\') AND ("id_cins" IS NULL OR trim("id_cins") = \'\')')
    check_rule_sql(offer.sql)
    assert keys(feed_offers(["figi", "isin", "cusip", "id_cins"]))[-1] == "one_identifier"  # after the one-row-per offers


def test_one_identifier_over_two_names_only_the_two():
    (offer,) = _one_identifier(["isin", "cusip", "price_date"])  # a price feed: after its one_row_per_key offer
    assert offer.element_keys == ["isin", "cusip"] and offer.description == "Every row has an ISIN or a CUSIP."
    assert offer.sql.count("IS NULL") == 2 and "id_cins" not in offer.sql
    (other,) = _one_identifier(["cusip", "id_cins"])
    assert other.description == "Every row has a CUSIP or a CINS."


def test_one_identifier_needs_two_of_the_three():
    assert _one_identifier(["isin", "price_date"]) == []
    assert _one_identifier(["figi"]) == []
    assert _one_identifier(["figi", "sedol", "ticker"]) == []


def test_one_identifier_flags_a_row_whose_codes_are_all_blank_not_one_with_a_code():
    (offer,) = _one_identifier(["isin", "cusip", "id_cins"])
    connection = duckdb.connect(":memory:")
    connection.execute("CREATE TABLE curated AS SELECT * FROM (VALUES (1, NULL, NULL, NULL), (2, '', '', ''), "
                       "(3, '  ', NULL, ''), (4, NULL, NULL, 'G1234X123'), (5, 'US0378331005', NULL, NULL), "
                       "(6, NULL, '037833100', NULL)) t(_row, isin, cusip, id_cins)")
    assert sorted(r[0] for r in connection.execute(offer.sql).fetchall()) == [1, 2, 3]


BBG = Path(__file__).resolve().parent.parent / "fixtures" / "bbg"
NO_IDENTIFIER = [12, 17, 35, 38, 53, 54, 55, 57, 79, 93, 97, 103, 107, 108, 138, 141, 159, 160, 162, 174, 180, 186, 199]


@pytest.mark.parametrize("name", ["BBG_Security_master.xlsx", "BBG_Security_master_v2.xlsx"])
def test_one_identifier_flags_exactly_the_23_rows_of_bhupens_files_in_the_sandbox(name, tmp_path):
    table, _ = read_xlsx_bytes((BBG / name).read_bytes(), original_name=name)
    (tmp_path / "file.csv").write_bytes(canonical_csv(table))
    (offer,) = _one_identifier(["figi", "isin", "cusip", "id_cins"])
    box = Sandbox(timeout_seconds=10)
    try:  # the engine's own path: the file as text, the mapped columns cast into `curated`, the lock, then the rule
        box.load_csv(tmp_path / "file.csv")
        box.execute(curated_sql([Found("ID_ISIN", "ID_ISIN", "isin", "string"), Found("ID_CUSIP", "ID_CUSIP", "cusip", "string"),
                                 Found("ID_CINS", "ID_CINS", "id_cins", "string")]))
        box.lock()
        assert box.run_rule(offer.sql) == NO_IDENTIFIER
    finally:
        box.close()


def test_the_feed_offers_of_a_security_master_fit_what_the_agent_is_sent():
    """7.42b: five one_row_per offers and one_identifier are six; the agent's input must take them (found by test_bbg_rules)."""
    from core.domain.rules import MAX_FEED_TEMPLATES

    offers = feed_offers(["figi", "id_bb_unique", "isin", "cusip", "parsekyable_des", "id_cins"])
    assert len(offers) == 6 and len(offers) <= MAX_FEED_TEMPLATES
