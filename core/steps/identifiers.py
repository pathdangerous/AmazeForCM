"""Identifier checks for mastering (phase 7.37b, T1; plan docs/plans/phase-7.37b.md, A3). Pure code: no model, no database.

problem(mnemonic, value) is None for a valid value, or the reason in words. Checked: ID_ISIN (ISO 6166: two letters, nine
letters or digits, a Luhn check digit over the letters turned into numbers), ID_CUSIP (eight letters or digits and the
double-add-double check digit), ID_SEDOL1 and ID_SEDOL2 (six consonants or digits, weights 1 3 1 7 3 9), ID_LEI (ISO 17442:
eighteen letters or digits and two check digits, mod 97 = 1) and ID_BB_GLOBAL (the FIGI shape only: two letters or digits,
G, eight consonants or digits, a digit). Any other mnemonic has no check. The value is judged exactly as delivered.
"""

from __future__ import annotations

import re
from collections.abc import Callable


def _value(c: str) -> int:
    return int(c) if c.isdigit() else ord(c) - 55  # A = 10


def _isin(v: str) -> str | None:
    if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", v):
        return "not an ISIN: 12 characters, two letters, nine letters or digits, a check digit"
    digits = "".join(str(_value(c)) for c in v[:11])
    total = 0
    for i, d in enumerate(reversed(digits)):
        n = int(d) * (2 if i % 2 == 0 else 1)
        total += n // 10 + n % 10
    want = (10 - total % 10) % 10
    return None if want == int(v[11]) else f"ISIN check digit is {v[11]}, should be {want}"


def _double_add_double(body: str) -> int:
    total = sum(sum(divmod(_value(c) * (2 if i % 2 else 1), 10)) for i, c in enumerate(body))
    return (10 - total % 10) % 10


def _cusip(v: str) -> str | None:
    if not re.fullmatch(r"[A-Z0-9]{8}[0-9]", v):
        return "not a CUSIP: 9 characters, eight letters or digits, a check digit"
    want = _double_add_double(v[:8])
    return None if want == int(v[8]) else f"CUSIP check digit is {v[8]}, should be {want}"


def _sedol(v: str) -> str | None:
    if not re.fullmatch(r"[B-DF-HJ-NP-TV-Z0-9]{6}[0-9]", v):
        return "not a SEDOL: 7 characters, six consonants or digits, a check digit"
    total = sum(_value(c) * w for c, w in zip(v[:6], (1, 3, 1, 7, 3, 9), strict=True))
    want = (10 - total % 10) % 10
    return None if want == int(v[6]) else f"SEDOL check digit is {v[6]}, should be {want}"


def _lei(v: str) -> str | None:
    if not re.fullmatch(r"[A-Z0-9]{18}[0-9]{2}", v):
        return "not an LEI: 20 characters, eighteen letters or digits, two check digits"
    ok = int("".join(str(_value(c)) for c in v)) % 97 == 1
    return None if ok else f"LEI check digits {v[18:]} are wrong"


def _figi(v: str) -> str | None:
    if re.fullmatch(r"[A-Z0-9]{2}G[B-DF-HJ-NP-TV-Z0-9]{8}[0-9]", v):
        return None
    return "not a FIGI: 12 characters, two letters or digits, G, eight consonants or digits, a digit"


CHECKED: dict[str, Callable[[str], str | None]] = {
    "ID_ISIN": _isin, "ID_CUSIP": _cusip, "ID_SEDOL1": _sedol, "ID_SEDOL2": _sedol, "ID_LEI": _lei, "ID_BB_GLOBAL": _figi}


def problem(mnemonic: str, value: str) -> str | None:
    check = CHECKED.get(mnemonic)
    return None if check is None else check(value)
