"""Phase 7.37a, T1: SYN_BBG_Security_Master v1 and v2, written by scripts/make_demo_data.py.

The files hold exactly the section map's 69 columns; every identifier passes its check digit (checked here by code of
its own, not the generator's); v2 changes what the plan says and nothing else; the other demo workbooks keep every cell
value they had before 7.37a (their xlsx bytes carry a timestamp, so their values are what is pinned).
"""

from __future__ import annotations

import csv
import hashlib
import re
import subprocess
import sys
from pathlib import Path

import openpyxl
import pytest

from core.steps.master_sections import load_sections

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "make_demo_data.py"
V1, V2 = "SYN_BBG_Security_Master_v1.csv", "SYN_BBG_Security_Master_v2.csv"
V3 = "SYN_BBG_Security_Master_v3.csv"  # phase 7.37b
# sha256 of every sheet title and row of values, measured on main ab18257 before 7.37a changed the script.
UNCHANGED = {
    "SYN_Bond_Reference_v1.xlsx": "1438b9ed67a74eef72ef67c026c679ff466992e2931cd0631c709a130782acf7",
    "SYN_Bond_Reference_v2.xlsx": "8b9cc87a61a9c748ff8a93da949c4cdae7b732269ea5d3750748ebd7c2a35bd3",
    "SYN_Bond_Reference_v2_breaking.xlsx": "0499eca3c087ffc88b83dd9bd82c92f19041bde03659546f43391ab8fe40cbe2",
    "SYN_EOD_Prices_v1_2026-11-30.xlsx": "a52e011a8f32a84c9147ccf30c564c32cc7b6afd0f61815573fd06b669badc6e",
    "SYN_EOD_Prices_v2_2026-12-01.xlsx": "53a8b1a9809c3ed626241c8b5a8decc49d2ba7edca33dec2fe839680e946b668",
    "SYN_EOD_Prices_v2_breaking_2026-12-01.xlsx": "54648dd74dec0a54d372cf768b418f2fb779e631e21e9a0f897948c78cb253fa",
    "SYN_EOD_Prices_v2_wrong_sheet_2026-12-01.xlsx": "aa3e32629907f7160a12bb825fd1e126fced843394eb392c7879814a8c960ca2",
}


@pytest.fixture(scope="module")
def folder(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("demo")
    subprocess.run([sys.executable, str(SCRIPT), str(out)], check=True, capture_output=True)
    return out


def read(folder: Path, name: str) -> tuple[list[str], list[dict[str, str]]]:
    with (folder / name).open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        return list(reader.fieldnames or []), list(reader)


# ---------------------------------------------------------------- check digits, written here on purpose

def _value(c: str) -> int:
    return int(c) if c.isdigit() else ord(c) - 55  # A = 10


def isin_ok(s: str) -> bool:
    if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}\d", s):
        return False
    digits = "".join(str(_value(c)) for c in s)
    total = sum(sum(divmod(int(d) * (2 if i % 2 else 1), 10)) for i, d in enumerate(reversed(digits)))
    return total % 10 == 0


def double_add_double(body: str) -> int:
    """The CUSIP check digit; FIGI and CINS use the same."""
    total = sum(sum(divmod(_value(c) * (2 if i % 2 else 1), 10)) for i, c in enumerate(body))
    return (10 - total % 10) % 10


def cusip_ok(s: str) -> bool:
    return bool(re.fullmatch(r"[0-9A-Z]{8}\d", s)) and double_add_double(s[:8]) == int(s[8])


def cins_ok(s: str) -> bool:
    return cusip_ok(s) and s[0].isalpha()


def figi_ok(s: str) -> bool:
    return bool(re.fullmatch(r"BBG[B-DF-HJ-NP-TV-Z0-9]{8}\d", s)) and double_add_double(s[:11]) == int(s[11])


def sedol_ok(s: str) -> bool:
    if not re.fullmatch(r"[B-DF-HJ-NP-TV-Z0-9]{6}\d", s) or not s[0].isalpha():  # a letter first: read as text
        return False
    total = sum(_value(c) * w for c, w in zip(s[:6], (1, 3, 1, 7, 3, 9)))
    return (10 - total % 10) % 10 == int(s[6])


def lei_ok(s: str) -> bool:
    return bool(re.fullmatch(r"[A-Z0-9]{18}\d{2}", s)) and int("".join(str(_value(c)) for c in s)) % 97 == 1


@pytest.mark.parametrize("check, good, bad", [(isin_ok, "US0378331005", "US0378331006"),
                                              (cusip_ok, "037833100", "037833101"),
                                              (figi_ok, "BBG000BLNNH6", "BBG000BLNNH7"),
                                              (sedol_ok, "B0YBKJ7", "B0YBKJ8"),
                                              (lei_ok, "529900T8BM49AURSDO55", "529900T8BM49AURSDO56")])
def test_the_checks_here_know_a_good_and_a_bad_digit(check, good, bad):
    assert check(good) and not check(bad)


# ---------------------------------------------------------------- the files

@pytest.mark.parametrize("name", [V1, V2])
def test_the_file_has_exactly_the_section_maps_columns_and_every_field_filled(folder, name):
    header, rows = read(folder, name)
    assert header == load_sections()["columns"]
    assert all(v.strip() for row in rows for v in row.values())
    assert len({r["ID_BB_GLOBAL"] for r in rows}) == len(rows)
    assert len({r["TICKER"] for r in rows}) == len(rows) and len({r["NAME"] for r in rows}) == len(rows)


@pytest.mark.parametrize("name", [V1, V2, V3])
def test_every_identifier_passes_its_check_digit(folder, name):
    _, rows = read(folder, name)
    for r in rows:
        assert figi_ok(r["ID_BB_GLOBAL"]), r["ID_BB_GLOBAL"]
        assert isin_ok(r["ID_ISIN"]), r["ID_ISIN"]
        assert cusip_ok(r["ID_CUSIP"]), r["ID_CUSIP"]
        assert cins_ok(r["ID_CINS"]), r["ID_CINS"]
        assert sedol_ok(r["ID_SEDOL1"]) and sedol_ok(r["ID_SEDOL2"]), (r["ID_SEDOL1"], r["ID_SEDOL2"])
        assert lei_ok(r["ID_LEI"]), r["ID_LEI"]
        assert r["ID_ISIN"][2:11] == r["ID_CUSIP"] or not r["ID_ISIN"].startswith("US")


def test_the_values_are_plausible_equities(folder):
    _, rows = read(folder, V1)
    assert len(rows) == 100
    assert {r["SECURITY_TYP"] for r in rows} == {"Common Stock"} and {r["MARKET_SECTOR_DES"] for r in rows} == {"Equity"}
    assert {r["ID_MIC_PRIM_EXCH"] for r in rows} <= {"XNYS", "XNAS", "XLON", "XETR", "XPAR", "XTKS"}
    assert all(re.fullmatch(r"[A-Z]{3}", r["CRNCY"]) and re.fullmatch(r"[A-Z]{2}", r["COUNTRY_ISO"]) for r in rows)
    assert all(r["PARSEKYABLE_DES"] == f"{r['TICKER']} {r['EXCH_CODE']} Equity" for r in rows)
    numbers = ("EQY_SH_OUT", "EQY_FREE_FLOAT_PCT", "EQY_DVD_YLD_IND", "EQY_BETA", "PAR_AMT", "MARKET_CAP", "CUR_MKT_CAP")
    assert all(float(r[n]) > 0 for r in rows for n in numbers)  # "is not negative" flags nothing
    assert all(0 < float(r["EQY_FREE_FLOAT_PCT"]) <= 100 for r in rows)
    assert len({(r["GICS_SECTOR_NAME"], r["BICS_LEVEL_1_SECTOR_NAME"]) for r in rows}) >= 5


def test_v2_changes_three_market_caps_a_name_and_a_sector_adds_three_and_drops_two(folder):
    _, one = read(folder, V1)
    _, two = read(folder, V2)
    a, b = {r["ID_BB_GLOBAL"]: r for r in one}, {r["ID_BB_GLOBAL"]: r for r in two}
    assert (len(set(b) - set(a)), len(set(a) - set(b)), len(two)) == (3, 2, 101)
    changed = {figi: sorted(k for k in a[figi] if a[figi][k] != b[figi][k]) for figi in set(a) & set(b)}
    changed = {figi: keys for figi, keys in changed.items() if keys}
    assert sorted(changed.values()) == [["CUR_MKT_CAP", "MARKET_CAP"]] * 3 + [["GICS_SECTOR_NAME", "INDUSTRY_SECTOR"],
                                                                               ["NAME"]]


def test_v3_moves_two_figis_adds_a_second_listing_and_a_record_whose_identifiers_disagree(folder):
    """Phase 7.37b, T5 (plan A17), built from v2: securities 30 and 60 of v1 get a new FIGI and keep everything else; a new
    row lists a non-US security's ISIN on another MIC with identifiers of its own; a new row carries the ISIN and MIC of one
    security and the SEDOL1 of another."""
    header, two = read(folder, V2)
    header3, three = read(folder, V3)
    _, one = read(folder, V1)
    assert header3 == header and len(three) == len(two) + 2
    for i, r in enumerate(two):
        changed = sorted(k for k in r if r[k] != three[i][k])
        moved = r["ID_BB_GLOBAL"] in (one[30]["ID_BB_GLOBAL"], one[60]["ID_BB_GLOBAL"])
        assert changed == (["ID_BB_GLOBAL"] if moved else []), (i, changed)
    listing, torn = three[-2], three[-1]
    base = next(r for r in two if r["ID_ISIN"] == listing["ID_ISIN"])
    assert not base["ID_ISIN"].startswith("US") and base["ID_MIC_PRIM_EXCH"] != listing["ID_MIC_PRIM_EXCH"]
    for m in ("ID_BB_GLOBAL", "ID_SEDOL1", "ID_SEDOL2", "ID_CUSIP", "ID_BB_UNIQUE", "TICKER"):
        assert listing[m] not in {r[m] for r in two}, m
    isin_of = next(r for r in two if r["ID_ISIN"] == torn["ID_ISIN"])
    sedol_of = next(r for r in two if r["ID_SEDOL1"] == torn["ID_SEDOL1"])
    assert isin_of is not sedol_of and torn["ID_MIC_PRIM_EXCH"] == isin_of["ID_MIC_PRIM_EXCH"]
    assert torn["ID_BB_GLOBAL"] not in {r["ID_BB_GLOBAL"] for r in two} and torn["ID_CUSIP"] not in {r["ID_CUSIP"] for r in two}
    assert len({r["ID_BB_GLOBAL"] for r in three}) == len(three)


def test_the_mock_maps_every_column_to_its_section_map_element(folder):
    """The candidates step 06 builds (the live seed glossary, the type DuckDB reads) and the mock's choice: exactly one
    element per column, the one the section map names. No tie, no cannot-map column."""
    import duckdb

    from core.domain.glossary import GlossaryElementDraft
    from core.domain.mapping import ColumnToMap
    from core.seed import load_seed_elements
    from core.steps.candidates import candidate_list
    from ports.llm.mock_rules import mapping

    fields = ("key", "name", "domain", "data_type", "definition", "aliases")
    glossary = [GlossaryElementDraft(**{k: e[k] for k in fields}) for e in load_seed_elements()]
    with duckdb.connect() as con:
        rel = con.sql("SELECT * FROM read_csv(?)", params=[str(folder / V1)])
        columns = [ColumnToMap(name=n, type=str(t), candidates=candidate_list(n, str(t), glossary))
                   for n, t in zip(rel.columns, rel.types, strict=True)]
    answers = {a["column"]: a["elements"] for a in mapping({"columns": [c.model_dump() for c in columns]})["answers"]}
    assert answers == {m: [key] for m, key in load_sections()["elements"].items()}


def test_the_other_demo_workbooks_keep_every_value(folder):
    for name, digest in UNCHANGED.items():
        wb = openpyxl.load_workbook(folder / name)
        h = hashlib.sha256()
        for ws in wb.worksheets:
            h.update(ws.title.encode())
            for row in ws.iter_rows(values_only=True):
                h.update(repr(row).encode())
        wb.close()
        assert h.hexdigest() == digest, name
