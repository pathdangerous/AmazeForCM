"""Writes the Amaze demo files: synthetic data only (no real instrument, issuer or vendor).

Two datasets, each with a version 1 and a version 2, plus variants for the exception demos:

Regular feed (daily): Synthetic EOD Prices, sheet SYN_EOD_Prices
  SYN_EOD_Prices_v1_2026-11-30.xlsx           clean first delivery (1 flagged row)
  SYN_EOD_Prices_v2_2026-12-01.xlsx           next day with drift and rule breaches (trust below 90: held)
  SYN_EOD_Prices_v2_breaking_2026-12-01.xlsx  QUOTE_CURRENCY column missing (breaking_held)
  SYN_EOD_Prices_v2_wrong_sheet_2026-12-01.xlsx  same data, sheet renamed (phase 7.29: breaking_held)

One-time onboarding: Synthetic Bond Reference, sheet SYN_Bond_Reference
  SYN_Bond_Reference_v1.xlsx           first load (1 flagged row)
  SYN_Bond_Reference_v2.xlsx           corrected re-issue with drift and rule breaches (held)
  SYN_Bond_Reference_v2_breaking.xlsx  CUSIP column missing (breaking_held)

Security master source (phase 7.37a): Synthetic Bloomberg security master, CSV, one column per in-scope mnemonic of
fixtures/masters/bbg_sections.json (69), equities only. Built after the two datasets above with a random generator of its
own, so their values are unchanged.
  SYN_BBG_Security_Master_v1.csv   100 equities, every field filled
  SYN_BBG_Security_Master_v2.csv   3 market caps, a name and a sector changed; 3 new securities; 2 gone (101 rows)
  SYN_BBG_Security_Master_v3.csv   7.37b, from v2: 2 new FIGIs with the same ISIN and MIC (kept IDs), the same ISIN on
                                   another MIC (a new ID), and a record whose ISIN and SEDOL1 name two securities (103 rows)

Second provider (phase 7.37c): a synthetic Refinitiv-style security master, built from Bloomberg v1 with a seed of its own
(make_rft(); fixtures/masters/ holds the committed reference, which tests/test_demo_rft_file.py compares byte for byte).
  SYN_RFT_Security_Master_v1.csv            100 rows: 88 matched, 1 invalid ISIN, 1 conflict, 10 Refinitiv-only
  SYN_RFT_Security_Master_v1_manifest.json  what each row is meant to test

Run: python make_demo_data.py [output folder]. Deterministic (fixed seed).
"""

from __future__ import annotations

import csv
import json
import random
import sys
from datetime import date, timedelta
from pathlib import Path

import openpyxl
from openpyxl.styles import Font

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent
rng = random.Random(20261202)


# ---------- identifiers (valid formats, visibly synthetic) ----------

def _isin_check(body: str) -> str:
    digits = "".join(str(int(c, 36)) for c in body)
    total = 0
    for i, d in enumerate(reversed(digits)):
        n = int(d)
        if i % 2 == 0:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return str((10 - total % 10) % 10)


def isin(country: str, n: int) -> str:
    body = f"{country}SYN{n:06d}"
    return body + _isin_check(body)


def _cusip_check(body: str) -> str:
    total = 0
    for i, c in enumerate(body):
        v = int(c) if c.isdigit() else ord(c) - 55
        if i % 2 == 1:
            v *= 2
        total += v // 10 + v % 10
    return str((10 - total % 10) % 10)


def cusip(n: int) -> str:
    body = f"S{n:05d}AB"
    return body + _cusip_check(body)


def lei(n: int) -> str:
    body = f"SYN0{n:012d}00"
    num = int("".join(str(int(c, 36)) for c in body))
    return body[:18] + f"{98 - num % 97:02d}"


# ---------- invented names ----------

PREFIX = ["Northwind", "Bluecrest", "Harbourline", "Silvergate", "Ironbridge", "Meridian", "Copperfield", "Lakeshore",
          "Granite", "Evergreen", "Brightwater", "Oakridge", "Redstone", "Clearpath", "Summit", "Highmoor", "Kestrel",
          "Larkspur", "Westmarch", "Aldermoor"]
SUFFIX = ["Holdings", "Industries", "Energy", "Logistics", "Pharma", "Foods", "Telecom", "Materials", "Capital",
          "Systems", "Retail", "Utilities"]
MARKETS = [("XNYS", "USD", "US"), ("XNAS", "USD", "US"), ("XLON", "GBP", "GB"), ("XETR", "EUR", "DE"),
           ("XPAR", "EUR", "FR"), ("XTKS", "JPY", "JP")]


def company(i: int) -> str:
    return f"{PREFIX[i % len(PREFIX)]} {SUFFIX[(i * 7) % len(SUFFIX)]}"


def ticker(i: int) -> str:
    letters = "ABCDEFGHJKLMNPQRSTUVWXYZ"
    a, b, c = letters[i % 24], letters[(i * 5) % 24], letters[(i * 11) % 24]
    return f"S{a}{b}{c}"


# ---------- writing ----------

def write(path: Path, sheet: str, header: list[str], rows: list[list]) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    ws.append(header)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for r in rows:
        ws.append(r)
    ws.freeze_panes = "A2"
    for col in ws.columns:
        width = max(len(str(c.value)) if c.value is not None else 0 for c in col)
        ws.column_dimensions[col[0].column_letter].width = min(max(width + 2, 10), 34)
    wb.save(path)


def reorder(header: list[str], rows: list[list], new_header: list[str]) -> list[list]:
    idx = [header.index(h) for h in new_header]
    return [[r[i] for i in idx] for r in rows]


def drop(header: list[str], rows: list[list], column: str) -> tuple[list[str], list[list]]:
    i = header.index(column)
    return header[:i] + header[i + 1:], [r[:i] + r[i + 1:] for r in rows]


# ---------- regular feed: daily end-of-day prices ----------

PRICE_HEADER = ["INSTRUMENT_KEY", "ISIN_CODE", "TICKER_SYMBOL", "MIC", "PRICING_DATE", "OPEN", "HIGH", "LOW", "CLOSE",
                "BID", "ASK", "MID", "TRADED_VOLUME", "QUOTE_CURRENCY", "PRICING_SOURCE", "PRICE_BASIS", "VWAP",
                "TURNOVER"]
N_EQUITIES = 120


def equities() -> list[dict]:
    out = []
    for i in range(N_EQUITIES):
        mic, ccy, country = MARKETS[i % len(MARKETS)]
        base = rng.uniform(500, 9000) if ccy == "JPY" else rng.uniform(8, 450)
        # Phase 7.32c: the first 80 equities carry the ISIN of the bond with the same number in SYN_Bond_Reference; the other
        # 40 keep an ISIN of their own that no bond has. Every ISIN stays unique (one row per key), and the cross-reference
        # rule "isin exists in syn_bond_reference" flags those 40 rows. No random number is used here.
        bond = i
        own = i >= N_BONDS
        out.append({"key": f"SYN-EQ-{i + 1:05d}",
                    "isin": isin(country, 100000 + i) if own else isin(COUNTRIES[bond % len(COUNTRIES)][0], 500000 + bond),
                    "ticker": ticker(i),
                    "mic": mic, "ccy": ccy, "base": base})
    return out


def price_row(e: dict, day: date) -> list:
    prev = e["base"]
    close = round(prev * (1 + rng.gauss(0, 0.015)), 2)
    open_ = round(prev * (1 + rng.gauss(0, 0.006)), 2)
    high = round(max(open_, close) * (1 + abs(rng.gauss(0, 0.006))), 2)
    low = round(min(open_, close) * (1 - abs(rng.gauss(0, 0.006))), 2)
    spread = max(0.01, round(close * 0.0008, 2))
    bid, ask = round(close - spread / 2, 2), round(close + spread / 2, 2)
    mid = round((bid + ask) / 2, 3)
    volume = rng.randrange(20_000, 4_000_000, 100)
    vwap = round((high + low + close) / 3, 3)
    e["base"] = close
    return [e["key"], e["isin"], e["ticker"], e["mic"], day, open_, high, low, close, bid, ask, mid, volume, e["ccy"],
            "SYN_VENDOR_EOD", "CLOSE", vwap, round(vwap * volume, 2)]


def make_prices() -> dict:
    eq = equities()
    d1, d2 = date(2026, 11, 30), date(2026, 12, 1)
    sheet = "SYN_EOD_Prices"

    v1 = [price_row(e, d1) for e in eq]
    v1[17][PRICE_HEADER.index("PRICING_SOURCE")] = None          # 1 flagged row: price source is present
    write(OUT / "SYN_EOD_Prices_v1_2026-11-30.xlsx", sheet, PRICE_HEADER, v1)

    v2 = [price_row(e, d2) for e in eq]
    vol = PRICE_HEADER.index("TRADED_VOLUME")
    for i in range(5, 85, 10):                                    # 8 rows: volume is not negative
        v2[i][vol] = -v2[i][vol]
    v2 += [list(v2[i]) for i in (30, 60, 90)]                     # 3 duplicates: 6 rows break one row per key
    mid = PRICE_HEADER.index("MID")
    for r in v2:                                                  # MID sent as text: DOUBLE to VARCHAR, still casts
        r[mid] = f"{r[mid]} "
    chg = [round((r[PRICE_HEADER.index("CLOSE")] / r[PRICE_HEADER.index("OPEN")] - 1) * 100, 3) for r in v2]
    header2 = list(PRICE_HEADER)
    hi, lo = header2.index("HIGH"), header2.index("LOW")
    header2[hi], header2[lo] = header2[lo], header2[hi]           # HIGH and LOW swapped: order only
    rows2 = reorder(PRICE_HEADER, v2, header2)
    header2.append("CHANGE_PCT")                                  # new column: additive
    rows2 = [r + [c] for r, c in zip(rows2, chg)]
    write(OUT / "SYN_EOD_Prices_v2_2026-12-01.xlsx", sheet, header2, rows2)

    hb, rb = drop(header2, rows2, "QUOTE_CURRENCY")               # template column missing: breaking
    write(OUT / "SYN_EOD_Prices_v2_breaking_2026-12-01.xlsx", sheet, hb, rb)
    write(OUT / "SYN_EOD_Prices_v2_wrong_sheet_2026-12-01.xlsx", "EOD_Prices_Export", header2, rows2)
    return {"v1_rows": len(v1), "v1_flagged": 1, "v2_rows": len(rows2), "v2_flagged": 8 + 6}


# ---------- one-time onboarding: bond reference ----------

BOND_HEADER = ["INSTRUMENT_ID", "ISIN", "CUSIP", "SECURITY_NAME", "ISSUER", "LEI", "ASSET_CATEGORY", "SECURITY_TYPE",
               "CCY", "RISK_COUNTRY", "ISSUANCE_DATE", "MATURITY", "COUPON", "ROUND_LOT", "LISTING_STATUS", "YTM",
               "SENIORITY", "CREDIT_RATING", "CALLABLE_FLAG"]
N_BONDS = 80
RATINGS = ["AAA", "AA+", "AA", "AA-", "A+", "A", "A-", "BBB+", "BBB", "BBB-", "BB+", "BB"]
SENIORITIES = ["Senior Unsecured", "Senior Secured", "Subordinated"]
COUNTRIES = [("US", "USD"), ("GB", "GBP"), ("DE", "EUR"), ("FR", "EUR"), ("NL", "EUR"), ("JP", "JPY")]


def bond_row(i: int) -> list:
    country, ccy = COUNTRIES[i % len(COUNTRIES)]
    issuer_no = i % 30
    issue = date(2016, 1, 4) + timedelta(days=rng.randrange(0, 3400))
    tenor = rng.choice([3, 5, 7, 10, 15, 20, 30])
    maturity = issue.replace(year=issue.year + tenor)
    coupon = round(rng.choice([0.5, 1.25, 2.0, 2.75, 3.5, 4.25, 5.0, 5.875, 6.5]), 3)
    ytm = round(coupon + rng.uniform(-0.8, 1.6), 3)
    gov = issuer_no >= 27
    return [f"SYN-BD-{i + 1:05d}", isin(country, 500000 + i), cusip(10000 + i),
            f"{company(issuer_no)} {coupon:g}% {maturity.year}" if not gov else f"Synthetic Treasury {coupon:g}% {maturity.year}",
            "Synthetic Treasury Office" if gov else f"{company(issuer_no)} plc",
            lei(issuer_no + 1), "Fixed Income", "Government Bond" if gov else "Corporate Bond", ccy, country,
            issue, maturity, coupon, rng.choice([100, 1000, 1000, 5000]),
            "Matured" if maturity < date(2026, 11, 30) else "Active", max(ytm, 0.05),
            "Senior Unsecured" if gov else rng.choice(SENIORITIES), "AA+" if gov else rng.choice(RATINGS),
            "N" if gov else rng.choice(["Y", "N", "N"])]


def with_abc(header: list[str], rows: list[list]) -> tuple[list[str], list[list]]:
    """Phase 7.30: a last column no glossary element fits, so the demo shows an unmapped column (A1, B2, C3, ...)."""
    return header + ["ABC"], [r + [f"{chr(65 + i % 26)}{i % 9 + 1}"] for i, r in enumerate(rows)]


def make_bonds() -> dict:
    sheet = "SYN_Bond_Reference"
    v1 = [bond_row(i) for i in range(N_BONDS)]
    v1[41][BOND_HEADER.index("YTM")] = -0.125                    # 1 flagged row: yield is not negative
    write(OUT / "SYN_Bond_Reference_v1.xlsx", sheet, *with_abc(BOND_HEADER, v1))

    v2 = [list(r) for r in v1] + [bond_row(i) for i in range(N_BONDS, N_BONDS + 2)]  # 2 new bonds
    v2[41][BOND_HEADER.index("YTM")] = 0.125                     # the v1 breach is corrected
    status = BOND_HEADER.index("LISTING_STATUS")
    for i in (3, 9, 22):
        v2[i][status] = "Called"                                 # status updates
    lot = BOND_HEADER.index("ROUND_LOT")
    for i in (2, 12, 26, 38, 49, 57, 66):                        # 7 rows: lot size not a multiple of 100
        v2[i][lot] = 250
    issuer = BOND_HEADER.index("ISSUER")
    for i in (7, 19, 33, 71):                                    # 4 rows: issuer is present (7.37a: was issuer name)
        v2[i][issuer] = None
    coupon = BOND_HEADER.index("COUPON")
    for r in v2:                                                 # COUPON sent as text: still casts
        r[coupon] = f"{r[coupon]} "
    header2 = list(BOND_HEADER)
    a, b = header2.index("ISSUANCE_DATE"), header2.index("MATURITY")
    header2[a], header2[b] = header2[b], header2[a]               # two columns swapped: order only
    rows2 = reorder(BOND_HEADER, v2, header2)
    header2.append("GREEN_BOND_FLAG")                             # new column: additive
    rows2 = [r + [rng.choice(["Y", "N", "N", "N"])] for r in rows2]
    write(OUT / "SYN_Bond_Reference_v2.xlsx", sheet, *with_abc(header2, rows2))

    hb, rb = drop(header2, rows2, "CUSIP")
    write(OUT / "SYN_Bond_Reference_v2_breaking.xlsx", sheet, *with_abc(hb, rb))
    return {"v1_rows": len(v1), "v1_flagged": 1, "v2_rows": len(rows2), "v2_flagged": 7 + 4}


# ---------- security master source (phase 7.37a): Bloomberg-shaped equities ----------

N_BBG = 100  # the columns are bbg_security()'s keys, in the section map's order (tests/test_demo_bbg_file.py checks)
# MIC, currency, country, country name, exchange code, composite code, exchange name, company form
BBG_MARKETS = [("XNYS", "USD", "US", "United States", "UN", "US", "New York Stock Exchange", "Inc"),
               ("XNAS", "USD", "US", "United States", "UW", "US", "Nasdaq", "Inc"),
               ("XLON", "GBP", "GB", "United Kingdom", "LN", "LN", "London Stock Exchange", "Plc"),
               ("XETR", "EUR", "DE", "Germany", "GY", "GR", "Xetra", "AG"),
               ("XPAR", "EUR", "FR", "France", "FP", "FP", "Euronext Paris", "SA"),
               ("XTKS", "JPY", "JP", "Japan", "JT", "JP", "Tokyo Stock Exchange", "KK")]
# Bloomberg sector, group, subgroup; GICS sector, industry group, industry, sub-industry; BICS levels 1 to 4
BBG_CLASSES = {
    "Systems": ("Technology", "Software", "Applications Software", "Information Technology", "Software & Services",
                "Software", "Application Software", "Technology", "Software & Tech Services", "Software",
                "Application Software"),
    "Pharma": ("Consumer, Non-cyclical", "Pharmaceuticals", "Medical-Drugs", "Health Care",
               "Pharmaceuticals, Biotechnology & Life Sciences", "Pharmaceuticals", "Pharmaceuticals", "Health Care",
               "Biotech & Pharma", "Pharmaceuticals", "Large Pharma"),
    "Energy": ("Energy", "Oil&Gas", "Oil Comp-Integrated", "Energy", "Energy", "Oil, Gas & Consumable Fuels",
               "Integrated Oil & Gas", "Energy", "Oil & Gas", "Oil & Gas Producers", "Integrated Oils"),
    "Capital": ("Financial", "Banks", "Commer Banks Non-US", "Financials", "Banks", "Banks", "Diversified Banks",
                "Financials", "Banking", "Banks", "Diversified Banks"),
    "Holdings": ("Financial", "Diversified Finan Serv", "Finance-Invest Bnkr/Brkr", "Financials", "Financial Services",
                 "Capital Markets", "Investment Banking & Brokerage", "Financials", "Financial Services",
                 "Institutional Financial Services", "Investment Banking"),
    "Logistics": ("Industrial", "Transportation", "Transport-Services", "Industrials", "Transportation",
                  "Air Freight & Logistics", "Air Freight & Logistics", "Industrials", "Industrial Services",
                  "Transportation & Logistics", "Logistics Services"),
    "Industries": ("Industrial", "Miscellaneous Manufactur", "Diversified Manufact Op", "Industrials", "Capital Goods",
                   "Industrial Conglomerates", "Industrial Conglomerates", "Industrials", "Industrial Products",
                   "Machinery", "Industrial Machinery"),
    "Retail": ("Consumer, Cyclical", "Retail", "Retail-Major Dept Store", "Consumer Discretionary",
               "Consumer Discretionary Distribution & Retail", "Broadline Retail", "Broadline Retail",
               "Consumer Discretionary", "Retail & Wholesale - Discretionary", "Retail - Discretionary",
               "Department Stores"),
    "Utilities": ("Utilities", "Electric", "Electric-Integrated", "Utilities", "Utilities", "Electric Utilities",
                  "Electric Utilities", "Utilities", "Utilities", "Electric Utilities", "Integrated Electric Utilities"),
    "Materials": ("Basic Materials", "Chemicals", "Chemicals-Diversified", "Materials", "Materials", "Chemicals",
                  "Diversified Chemicals", "Materials", "Chemicals", "Chemicals", "Diversified Chemicals"),
    "Telecom": ("Communications", "Telecommunications", "Telephone-Integrated", "Communication Services",
                "Telecommunication Services", "Diversified Telecommunication Services",
                "Integrated Telecommunication Services", "Communications", "Telecommunications", "Telecom Carriers",
                "Wireless Telecom"),
    "Foods": ("Consumer, Non-cyclical", "Food", "Food-Misc/Diversified", "Consumer Staples", "Food, Beverage & Tobacco",
              "Food Products", "Packaged Foods & Meats", "Consumer Staples", "Consumer Staple Products", "Food",
              "Packaged Food"),
}
CLASS_COLUMNS = ["INDUSTRY_SECTOR", "INDUSTRY_GROUP", "INDUSTRY_SUBGROUP", "GICS_SECTOR_NAME",
                 "GICS_INDUSTRY_GROUP_NAME", "GICS_INDUSTRY_NAME", "GICS_SUB_INDUSTRY_NAME", "BICS_LEVEL_1_SECTOR_NAME",
                 "BICS_LEVEL_2_INDUSTRY_GROUP_NAME", "BICS_LEVEL_3_INDUSTRY_NAME", "BICS_LEVEL_4_SUB_INDUSTRY_NAME"]
FIGI_CHARS = "0123456789BCDFGHJKLMNPQRSTVWXYZ"  # digits and consonants


def _double_add_double(body: str) -> str:
    """The check digit of a CUSIP, a CINS and a FIGI: letters are A=10..Z=35, every second value doubled, digits summed."""
    total = 0
    for i, c in enumerate(body):
        v = int(c) if c.isdigit() else ord(c) - 55
        v *= 2 if i % 2 else 1
        total += v // 10 + v % 10
    return str((10 - total % 10) % 10)


def figi(n: int) -> str:
    body = ""
    for _ in range(8):
        n, r = divmod(n, len(FIGI_CHARS))
        body = FIGI_CHARS[r] + body
    return "BBG" + body + _double_add_double("BBG" + body)


def lei_iso(n: int) -> str:
    """ISO 17442: two check digits over the 18 characters followed by "00". (lei() above leaves out the "00", so its
    LEIs do not pass; it stays as it is because the bond files must keep their values.)"""
    base = f"SYN0{n:012d}00"
    num = int("".join(str(int(c, 36)) for c in base + "00"))
    return base + f"{98 - num % 97:02d}"


def sedol(first: str, n: int) -> str:
    body = f"{first}{n % 100000:05d}"
    total = sum((int(c) if c.isdigit() else ord(c) - 55) * w for c, w in zip(body, (1, 3, 1, 7, 3, 9)))
    return body + str((10 - total % 10) % 10)


def bbg_security(i: int, name: tuple[str, str], tickers: set[str], g: random.Random) -> dict:
    mic, ccy, country, country_name, exch, comp, exch_name, form = BBG_MARKETS[i % len(BBG_MARKETS)]
    prefix, suffix = name
    while (tick := "".join(g.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ") for _ in range(4))) in tickers:
        pass
    tickers.add(tick)
    cusip_ = f"Y{i:05d}10" + _double_add_double(f"Y{i:05d}10")
    body = f"US{cusip_}" if country == "US" else f"{country}SB{i:07d}"  # a US ISIN holds the CUSIP
    isin_ = body + _isin_check(body)
    cins_ = f"{country[0]}{i:05d}10" + _double_add_double(f"{country[0]}{i:05d}10")
    long_name = f"{prefix} {suffix} {form}"
    group = i // 10
    price = g.uniform(500, 9000) if ccy == "JPY" else g.uniform(10, 400)
    shares = round(g.uniform(50, 5000), 3)                       # millions
    cap = round(price * shares, 2)
    dvd = round(g.uniform(0.2, 6.5), 3)
    row = {
        "ID_BB_GLOBAL": figi(i * 104729 + 7777), "ID_BB_UNIQUE": f"EQ{10**15 + i * 13:016d}",
        "ID_BB_COMPANY": 1000000 + i * 7, "ID_BB_SEC_NUM_DES": tick, "ID_BB_SEC_NUM_SRC": 8 + i % 3,
        "ID_ISIN": isin_, "ID_CUSIP": cusip_, "ID_SEDOL1": sedol("B", i * 37 + 1000),
        "ID_SEDOL2": sedol("C", i * 37 + 1000), "ID_COMMON": 100000000 + i * 1013, "ID_WERTPAPIER": f"A{i * 7919 + 12345:05X}"[:6],
        "ID_CINS": cins_, "ID_BB_PARENT_CO": 2000000 + group, "ID_BB_ULTIMATE_PARENT_CO": 3000000 + group // 3,
        "ID_LEI": lei_iso(1000 + i), "ID_MIC_PRIM_EXCH": mic,
        "NAME": f"{prefix} {suffix}".upper(), "LONG_COMP_NAME": long_name,
        "SHORT_NAME": f"{prefix[:8]} {suffix[:4]}".upper(), "TICKER": tick, "SECURITY_TYP": "Common Stock",
        "SECURITY_TYP2": "Common Stock", "MARKET_SECTOR_DES": "Equity", "MARKET_SECTOR": 2, "SECURITY_DES": tick,
        "ISSUER": f"{prefix} {suffix}".upper(), "ISSUER_NAME": long_name, "PARSEKYABLE_DES": f"{tick} {exch} Equity",
        "FEED_SOURCE": "SYN_BBG", "COUNTRY": country, "COUNTRY_ISO": country, "COUNTRY_FULL_NAME": country_name,
        "COUNTRY_OF_DOMICILE": country, "COUNTRY_OF_RISK": country, "EXCH_CODE": exch,
        "PRIMARY_EXCHANGE_NAME": exch_name, "CRNCY": ccy, "QUOTE_CRNCY": ccy, "SETTLE_CRNCY": ccy,
        "EQY_PRIM_SECURITY_COMP_EXCH": comp,
        **dict(zip(CLASS_COLUMNS, BBG_CLASSES[suffix])),
        "EQY_SH_OUT": shares, "EQY_FREE_FLOAT_PCT": round(g.uniform(35, 99.5), 2), "EQY_SH_OUT_REAL": round(shares * 1e6),
        "EQY_PRIM_SHARES_OUT": shares, "EQY_DVD_YLD_IND": dvd, "EQY_DVD_YLD_12M": round(dvd * g.uniform(0.85, 1.1), 3),
        "EQY_BETA": round(g.uniform(0.35, 1.85), 3),
        "EQY_SPLIT_DT": date(2004, 1, 5) + timedelta(days=g.randrange(0, 7300)),
        "EQY_SPLIT_RATIO": g.choice([1.5, 2.0, 3.0, 4.0]), "VOTING_RIGHTS": 1.0, "PAR_AMT": g.choice([0.001, 0.01, 0.1, 1.0]),
        "MARKET_CAP": cap, "CUR_MKT_CAP": round(cap * g.uniform(0.98, 1.02), 2),
        "LEGAL_ENTITY": long_name, "PARENT_COMP_NAME": f"{PREFIX[group]} Group {form}",
        "ULT_PARENT_COMP_NAME": f"{PREFIX[group // 3]} Group {form}", "CNTRY_OF_INCORPORATION": country,
        "CNTRY_OF_RISK": country,
    }
    return row


def write_csv(path: Path, rows: list[dict]) -> None:
    columns = list(rows[0])
    with path.open("w", encoding="utf-8", newline="") as f:
        out = csv.writer(f)
        out.writerow(columns)
        for r in rows:
            out.writerow([r[c].isoformat() if isinstance(r[c], date) else r[c] for c in columns])


def make_bbg() -> dict:
    g = random.Random(20261207)                                 # its own: the files above keep their values
    names = [(p, s) for s in SUFFIX for p in PREFIX]
    g.shuffle(names)
    tickers: set[str] = set()
    every = [bbg_security(i, names[i], tickers, g) for i in range(N_BBG + 3)]
    v1 = every[:N_BBG]
    write_csv(OUT / "SYN_BBG_Security_Master_v1.csv", v1)

    v2 = [dict(r) for i, r in enumerate(v1) if i not in (5, 95)]  # 2 gone
    by_figi = {r["ID_BB_GLOBAL"]: r for r in v2}
    for i in (10, 40, 70):                                       # 3 market caps move
        r = by_figi[v1[i]["ID_BB_GLOBAL"]]
        r["MARKET_CAP"], r["CUR_MKT_CAP"] = round(r["MARKET_CAP"] * 1.08, 2), round(r["CUR_MKT_CAP"] * 1.08, 2)
    by_figi[v1[25]["ID_BB_GLOBAL"]]["NAME"] += " GROUP"         # a name
    moved = by_figi[v1[55]["ID_BB_GLOBAL"]]                     # a sector (Bloomberg's and GICS's)
    other = next(c for c in BBG_CLASSES.values() if c[0] != moved["INDUSTRY_SECTOR"] and c[3] != moved["GICS_SECTOR_NAME"])
    moved["INDUSTRY_SECTOR"], moved["GICS_SECTOR_NAME"] = other[0], other[3]
    v2 += every[N_BBG:]                                          # 3 new
    write_csv(OUT / "SYN_BBG_Security_Master_v2.csv", v2)

    # v3 (phase 7.37b), from v2: the master recognises a security by any identifier
    v3 = [dict(r) for r in v2]
    by_figi = {r["ID_BB_GLOBAL"]: r for r in v3}
    for i in (30, 60):                                           # a new FIGI, the same ISIN and MIC: they keep their IDs
        by_figi[v1[i]["ID_BB_GLOBAL"]]["ID_BB_GLOBAL"] = figi((1000 + i) * 104729 + 7777)

    def own_ids(row: dict, n: int) -> dict:
        """The identifiers a new listing has of its own (a FIGI, SEDOLs, a CUSIP, a CINS, a ticker)."""
        while (tick := "".join(g.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ") for _ in range(4))) in tickers:
            pass
        tickers.add(tick)
        body = f"Y{n:05d}10"
        cins_body = f"{row['COUNTRY'][0]}{n:05d}10"
        return {**row, "ID_BB_GLOBAL": figi(n * 104729 + 7777), "ID_BB_UNIQUE": f"EQ{10**15 + n * 13:016d}",
                "ID_SEDOL1": sedol("B", n * 37 + 1000), "ID_SEDOL2": sedol("C", n * 37 + 1000),
                "ID_CUSIP": body + _double_add_double(body), "ID_CINS": cins_body + _double_add_double(cins_body),
                "TICKER": tick, "ID_BB_SEC_NUM_DES": tick, "SECURITY_DES": tick,
                "PARSEKYABLE_DES": f"{tick} {row['EXCH_CODE']} Equity"}

    london = v1[14]                                              # GB, XLON: the same ISIN listed on Xetra, a new ID
    xetra = {**london, "ID_MIC_PRIM_EXCH": "XETR", "EXCH_CODE": "GY", "PRIMARY_EXCHANGE_NAME": "Xetra",
             "EQY_PRIM_SECURITY_COMP_EXCH": "GR", "CRNCY": "EUR", "QUOTE_CRNCY": "EUR", "SETTLE_CRNCY": "EUR"}
    torn = {**own_ids(v1[20], 201), "ID_SEDOL1": v1[21]["ID_SEDOL1"]}  # ISIN and MIC of 20, SEDOL1 of 21: a conflict
    v3 += [own_ids(xetra, 200), torn]
    write_csv(OUT / "SYN_BBG_Security_Master_v3.csv", v3)
    return {"v1_rows": len(v1), "v2_rows": len(v2), "v3_rows": len(v3)}


# ---------- second provider (phase 7.37c): a Refinitiv-style equity security master, built from Bloomberg v1 ----------
# What each row tests (the owner's generator, folded in; fixtures/masters/ holds the reference file and its manifest):
#   88 matched     same ISIN and exchange MIC as a Bloomberg security (7.37b step 3), plus the same CUSIP, SEDOL1 and LEI.
#    1 invalid     a Bloomberg security whose ISIN has a wrong check digit; its SEDOL1 is valid and matches (step 4).
#    1 conflict    ISIN and MIC of one Bloomberg security, SEDOL1 of another (a conflict for a person).
#   10 rft_only    securities Bloomberg doesn't have: new valid identifiers, so each gets a new internal ID.
#   10 Bloomberg securities are not in this file (they stay Bloomberg-only in the gold copy).
# Field differences on the 88 matched rows, for the gold copy's per-field hierarchy: COMMON_NAME title case (format only);
# ORG_NAME 5 rows punctuated differently; SHARES_OUTSTANDING 30 rows differ by 0.3% to 2%; FREE_FLOAT_PCT 20 rows by 0.5 to
# 4 points; MARKET_CAP follows the shares; DIVIDEND_YIELD 15 differ, 6 blank; BETA every row differs, 8 blank; GICS_SECTOR 5
# rows name another sector; COUNTRY_OF_INC 3 differ. Refinitiv-only: RIC, PERM_ID, ISSUER_PERM_ID, TRBC_ECONOMIC_SECTOR,
# TRBC_INDUSTRY.

RFT_SEED = 20261207
RFT_COLUMNS = ["RIC", "PERM_ID", "ISSUER_PERM_ID", "ISIN", "CUSIP", "SEDOL", "MIC", "TICKER", "COMMON_NAME", "ORG_NAME",
               "LEI", "CURRENCY", "EXCHANGE_COUNTRY", "COUNTRY_OF_INC", "INSTRUMENT_TYPE", "ASSET_CATEGORY", "GICS_SECTOR",
               "TRBC_ECONOMIC_SECTOR", "TRBC_INDUSTRY", "SHARES_OUTSTANDING", "FREE_FLOAT_PCT", "MARKET_CAP",
               "DIVIDEND_YIELD", "BETA", "AS_OF_DATE"]
RFT_AS_OF = "2026-12-01"
RIC_SUFFIX = {"XNYS": "N", "XNAS": "O", "XLON": "L", "XPAR": "PA", "XETR": "DE", "XTKS": "T", "XHKG": "HK",
              "XTSE": "TO", "XASX": "AX", "XSWX": "S", "XAMS": "AS", "XMIL": "MI"}
TRBC = {"Information Technology": ("Technology", "Software & IT Services"), "Financials": ("Financials", "Banking Services"),
        "Health Care": ("Healthcare", "Pharmaceuticals"), "Energy": ("Energy", "Oil & Gas"),
        "Industrials": ("Industrials", "Machinery, Tools, Heavy Vehicles"),
        "Consumer Discretionary": ("Consumer Cyclicals", "Specialty Retailers"),
        "Consumer Staples": ("Consumer Non-Cyclicals", "Food & Drug Retailing"),
        "Materials": ("Basic Materials", "Chemicals"), "Utilities": ("Utilities", "Electric Utilities"),
        "Communication Services": ("Technology", "Telecommunications Services"),
        "Real Estate": ("Real Estate", "Real Estate Operations")}
GICS = sorted(TRBC)


def _lei_check(body18: str) -> str:
    """ISO 17442: the two check digits of 18 characters (computed over them followed by "00")."""
    return f"{98 - int(''.join(str(int(c, 36)) for c in body18 + '00')) % 97:02d}"


def _title(s: str) -> str:
    return " ".join(w.capitalize() for w in s.split())


def make_rft() -> dict:
    g = random.Random(RFT_SEED)                                  # its own: every file above keeps its values
    with (OUT / "SYN_BBG_Security_Master_v1.csv").open(newline="", encoding="utf-8") as f:
        bbg = list(csv.DictReader(f))
    assert len(bbg) == N_BBG, "expects the 100-row Bloomberg v1"

    order = list(range(N_BBG))
    g.shuffle(order)
    absent = sorted(order[:10])                                  # Bloomberg-only
    invalid_i, conflict_i, conflict_sedol_from = order[10], order[11], order[12]
    matched = sorted(order[12:])                                 # 88 clean matches (order[12] also lends its SEDOL)

    def pick(pool: list[int], k: int) -> set[int]:
        return set(g.sample(pool, k))

    shares_diff, ff_diff = pick(matched, 30), pick(matched, 20)
    dvd_diff, dvd_blank = pick(matched, 15), pick(matched, 6)
    beta_blank, gics_diff = pick(matched, 8), pick(matched, 5)
    inc_diff, org_diff = pick(matched, 3), pick(matched, 5)

    rows: list[dict] = []
    manifest: dict = {"seed": RFT_SEED, "source": "SYN_BBG_Security_Master_v1.csv", "rows": []}

    def from_bbg(i: int, kind: str) -> dict:
        b = bbg[i]
        shares = float(b["EQY_SH_OUT"])
        price = float(b["MARKET_CAP"]) / shares
        ff = float(b["EQY_FREE_FLOAT_PCT"])
        dvd = float(b["EQY_DVD_YLD_IND"])
        notes = []
        if i in shares_diff:
            shares = round(shares * (1 + g.choice([-1, 1]) * g.uniform(0.003, 0.02)), 3)
            notes.append("shares_outstanding_differs")
        if i in ff_diff:
            ff = round(min(99.9, max(1.0, ff + g.choice([-1, 1]) * g.uniform(0.5, 4))), 2)
            notes.append("free_float_differs")
        if i in dvd_diff:
            dvd = round(dvd * g.uniform(0.8, 1.2), 3)
            notes.append("dividend_yield_differs")
        gics = b["GICS_SECTOR_NAME"]
        if i in gics_diff:
            gics = g.choice([s for s in GICS if s != gics])
            notes.append("gics_sector_differs")
        inc = b["CNTRY_OF_INCORPORATION"]
        if i in inc_diff:
            inc = g.choice([c for c in ("NL", "IE", "LU", "GB", "US") if c != inc])
            notes.append("country_of_inc_differs")
        org = b["LONG_COMP_NAME"]
        if i in org_diff:
            org = org + "." if not org.endswith(".") else org[:-1]
            notes.append("org_name_punctuation")
        trbc = TRBC.get(b["GICS_SECTOR_NAME"], ("Technology", "Software & IT Services"))
        row = {
            "RIC": f"{b['TICKER']}.{RIC_SUFFIX.get(b['ID_MIC_PRIM_EXCH'], 'X')}",
            "PERM_ID": str(55000000000 + i * 131), "ISSUER_PERM_ID": str(44000000000 + i * 97),
            "ISIN": b["ID_ISIN"], "CUSIP": b["ID_CUSIP"], "SEDOL": b["ID_SEDOL1"], "MIC": b["ID_MIC_PRIM_EXCH"],
            "TICKER": b["TICKER"], "COMMON_NAME": _title(b["NAME"]), "ORG_NAME": org, "LEI": b["ID_LEI"],
            "CURRENCY": b["CRNCY"], "EXCHANGE_COUNTRY": b["COUNTRY"], "COUNTRY_OF_INC": inc,
            "INSTRUMENT_TYPE": "Ordinary Share", "ASSET_CATEGORY": "Equity", "GICS_SECTOR": gics,
            "TRBC_ECONOMIC_SECTOR": trbc[0], "TRBC_INDUSTRY": trbc[1],
            "SHARES_OUTSTANDING": f"{shares:.3f}", "FREE_FLOAT_PCT": f"{ff:.2f}",
            "MARKET_CAP": f"{price * shares:.2f}",
            "DIVIDEND_YIELD": "" if i in dvd_blank else f"{dvd:.3f}",
            "BETA": "" if i in beta_blank else f"{float(b['EQY_BETA']) * g.uniform(0.9, 1.1):.3f}",
            "AS_OF_DATE": RFT_AS_OF,
        }
        if i in dvd_blank:
            notes.append("dividend_yield_blank")
        if i in beta_blank:
            notes.append("beta_blank")
        manifest["rows"].append({"kind": kind, "bbg_row": i + 1, "bbg_figi": b["ID_BB_GLOBAL"], "isin": row["ISIN"],
                                 "notes": notes})
        return row

    for i in matched:
        rows.append(from_bbg(i, "matched"))

    r = from_bbg(invalid_i, "invalid_isin_matches_by_sedol")    # the ISIN's check digit is wrong; SEDOL1 matches
    good = r["ISIN"]
    r["ISIN"] = good[:-1] + str((int(good[-1]) + 1) % 10)
    manifest["rows"][-1].update(isin=r["ISIN"], valid_isin=good)
    rows.append(r)

    r = from_bbg(conflict_i, "conflict_isin_vs_sedol")           # ISIN and MIC of one security, SEDOL1 of another
    r["SEDOL"] = bbg[conflict_sedol_from]["ID_SEDOL1"]
    manifest["rows"][-1].update(sedol_points_to_bbg_row=conflict_sedol_from + 1,
                                sedol_points_to_figi=bbg[conflict_sedol_from]["ID_BB_GLOBAL"])
    rows.append(r)

    markets = [("XNYS", "US", "USD"), ("XLON", "GB", "GBP"), ("XETR", "DE", "EUR"), ("XTKS", "JP", "JPY"),
               ("XNAS", "US", "USD")]
    for k in range(10):                                          # 10 securities Bloomberg doesn't have
        n = 900 + k
        mic, country, ccy = markets[k % len(markets)]
        cbody = f"R{n:05d}10"
        cusip_ = cbody + _double_add_double(cbody)
        ibody = f"US{cusip_}" if country == "US" else f"{country}RF{n:07d}"
        lbody = f"RFTSYN{n:012d}"
        tick = "".join(g.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ") for _ in range(4))
        sector = g.choice(GICS)
        trbc = TRBC[sector]
        shares = round(g.uniform(50, 3000), 3)
        price = g.uniform(500, 9000) if ccy == "JPY" else g.uniform(10, 400)
        name = f"Rivermark {['Holdings', 'Labs', 'Energy', 'Foods', 'Capital'][k % 5]} {k + 1}"
        isin_ = ibody + _isin_check(ibody)
        rows.append({
            "RIC": f"{tick}.{RIC_SUFFIX[mic]}", "PERM_ID": str(56000000000 + k * 131),
            "ISSUER_PERM_ID": str(45000000000 + k * 97), "ISIN": isin_, "CUSIP": cusip_,
            "SEDOL": sedol("R", n * 37 + 2000), "MIC": mic, "TICKER": tick, "COMMON_NAME": name,
            "ORG_NAME": f"{name} plc" if country == "GB" else f"{name} Inc", "LEI": lbody + _lei_check(lbody),
            "CURRENCY": ccy, "EXCHANGE_COUNTRY": country, "COUNTRY_OF_INC": country,
            "INSTRUMENT_TYPE": "Ordinary Share", "ASSET_CATEGORY": "Equity", "GICS_SECTOR": sector,
            "TRBC_ECONOMIC_SECTOR": trbc[0], "TRBC_INDUSTRY": trbc[1], "SHARES_OUTSTANDING": f"{shares:.3f}",
            "FREE_FLOAT_PCT": f"{g.uniform(35, 99):.2f}", "MARKET_CAP": f"{price * shares:.2f}",
            "DIVIDEND_YIELD": f"{g.uniform(0.2, 6):.3f}", "BETA": f"{g.uniform(0.4, 1.8):.3f}", "AS_OF_DATE": RFT_AS_OF,
        })
        manifest["rows"].append({"kind": "rft_only", "isin": isin_, "notes": []})

    manifest["absent_bbg_rows"] = [i + 1 for i in absent]
    manifest["absent_bbg_figis"] = [bbg[i]["ID_BB_GLOBAL"] for i in absent]
    manifest["counts"] = {
        "rows": len(rows), "matched": 88, "invalid_isin_matches_by_sedol": 1, "conflict_isin_vs_sedol": 1,
        "rft_only": 10, "bbg_only": 10, "shares_outstanding_differs": len(shares_diff),
        "free_float_differs": len(ff_diff), "dividend_yield_differs": len(dvd_diff),
        "dividend_yield_blank": len(dvd_blank), "beta_blank": len(beta_blank), "gics_sector_differs": len(gics_diff),
        "country_of_inc_differs": len(inc_diff), "org_name_punctuation": len(org_diff)}

    rows.sort(key=lambda row: row["ISIN"])
    with (OUT / "SYN_RFT_Security_Master_v1.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=RFT_COLUMNS)                # the csv module's CRLF, as the reference holds
        w.writeheader()
        w.writerows(rows)
    with (OUT / "SYN_RFT_Security_Master_v1_manifest.json").open("w", newline="\n", encoding="utf-8") as f:
        f.write(json.dumps(manifest, indent=2))
    return manifest["counts"]


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for name, s in (("prices", make_prices()), ("bonds", make_bonds())):
        t1 = 100 * (s["v1_rows"] - s["v1_flagged"]) / s["v1_rows"]
        t2 = 100 * (s["v2_rows"] - s["v2_flagged"]) / s["v2_rows"]
        print(f"{name}: v1 {s['v1_rows']} rows, {s['v1_flagged']} flagged, trust {t1:.1f}; "
              f"v2 {s['v2_rows']} rows, {s['v2_flagged']} flagged, trust {t2:.1f}")
    s = make_bbg()  # its trust scores are measured, not stated: tests/test_demo_bbg_scores.py
    print(f"bbg security master: v1 {s['v1_rows']} rows; v2 {s['v2_rows']} rows; v3 {s['v3_rows']} rows")
    print(f"rft security master: {make_rft()}")  # 7.37c: from Bloomberg v1, after it
