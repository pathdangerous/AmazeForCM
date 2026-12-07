"""Phase 7.37b, T1 (plan A3): the identifier checks mastering applies. Pure code, no database. problem() is None for a valid
value and the reason otherwise; a mnemonic with no check is never a problem."""

from __future__ import annotations

import pytest

from core.steps.identifiers import CHECKED, problem


@pytest.mark.parametrize(("mnemonic", "value"), [
    ("ID_ISIN", "US0378331005"), ("ID_ISIN", "GB0002634946"), ("ID_ISIN", "USY000001021"),
    ("ID_CUSIP", "037833100"), ("ID_CUSIP", "Y00000102"),  # the demo file's first: inside USY000001021
    ("ID_SEDOL1", "B0YBKJ7"), ("ID_SEDOL1", "0263494"), ("ID_SEDOL2", "B0YBKJ7"),
    ("ID_LEI", "529900T8BM49AURSDO55"),
    ("ID_BB_GLOBAL", "BBG000BLNNH6"), ("ID_BB_GLOBAL", "BBG000BLNNH7"),  # the shape only, as the owner asked
])
def test_a_valid_value_has_no_problem(mnemonic, value):
    assert problem(mnemonic, value) is None


@pytest.mark.parametrize(("mnemonic", "value", "words"), [
    ("ID_ISIN", "US0378331006", "check digit"),
    ("ID_ISIN", "US037833100", "12 characters"),
    ("ID_ISIN", "1S0378331005", "12 characters"),  # the first two are letters
    ("ID_CUSIP", "037833101", "check digit"),
    ("ID_CUSIP", "03783310", "9 characters"),
    ("ID_SEDOL1", "B0YBKJ8", "check digit"),
    ("ID_SEDOL1", "B0YAKJ7", "7 characters"),  # no vowels in a SEDOL
    ("ID_SEDOL2", "B0YBKJ", "7 characters"),
    ("ID_LEI", "529900T8BM49AURSDO56", "check digits"),
    ("ID_LEI", "529900T8BM49AURSDO5", "20 characters"),
    ("ID_BB_GLOBAL", "BBA000BLNNH6", "FIGI"),  # the third character is G
    ("ID_BB_GLOBAL", "BBG000BLANH6", "FIGI"),  # no vowels
    ("ID_BB_GLOBAL", "BBG000BLNNHX", "FIGI"),  # ends in a digit
])
def test_an_invalid_value_says_why(mnemonic, value, words):
    reason = problem(mnemonic, value)
    assert reason is not None and words in reason, reason


def test_only_the_five_kinds_are_checked_and_case_and_spaces_are_not_forgiven():
    assert set(CHECKED) == {"ID_ISIN", "ID_CUSIP", "ID_SEDOL1", "ID_SEDOL2", "ID_LEI", "ID_BB_GLOBAL"}
    assert problem("ID_WERTPAPIER", "anything at all") is None and problem("TICKER", "x") is None
    assert problem("ID_ISIN", "us0378331005") is not None and problem("ID_ISIN", " US0378331005") is not None
