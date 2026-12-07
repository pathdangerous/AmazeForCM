"""Phase 7.37a: Bhupen's Bloomberg sections, the one map the security master is laid out by.

build_sections() reads the skeleton (fixtures/masters/Bloomberg_SM_Feed.csv: section, section_title, order, mnemonic,
description) and keeps the sections in scope, each with the table it is written to. A mnemonic listed in two of them is one
column of the file (`columns`, first-seen order) and is written to each section's table. fixtures/masters/bbg_sections.json
is what this builds (scripts/make_bbg_sections.py prints it; tests/test_bbg_sections.py compares). Pure: no database.
"""

from __future__ import annotations

import csv
import json
from functools import cache
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SKELETON_FILE = ROOT / "fixtures" / "masters" / "Bloomberg_SM_Feed.csv"
SECTIONS_FILE = ROOT / "fixtures" / "masters" / "bbg_sections.json"

# Section -> table (the brief, taken literally); F, G, H and I are out of scope.
TABLES = {"A": "security_xref", "B": "security_master", "C": "security_master", "D": "security_master",
          "E": "security_equity", "J": "security_issuer"}
PROVIDER, PROVIDER_ID = "bloomberg", "ID_BB_GLOBAL"
# Phase 7.37c: the providers a master source may be (migration 0057 CHECKs the same list), and each provider's own id: the
# element its records carry it in and the name it is shown by. Bloomberg's copy is the section tables; Refinitiv's is
# security_source_values, by element.
PROVIDERS = ("bloomberg", "refinitiv")
PROVIDER_IDS = {"bloomberg": ("figi", PROVIDER_ID), "refinitiv": ("perm_id", "PERM_ID")}
# The glossary element each column is read by is the mnemonic in lower case, except where an existing seed element holds the
# same concept: ID_ISIN and ID_CUSIP (7.37a: a new element would tie with their aliases), and eight more, which the seed
# reads through the mnemonic as an alias (7.37b, T0: the owner's decision on the 7.37a plan, section 9).
REUSED = {"ID_ISIN": "isin", "ID_CUSIP": "cusip",
          "ID_BB_GLOBAL": "figi", "ID_SEDOL1": "sedol", "ID_LEI": "issuer_lei", "ID_MIC_PRIM_EXCH": "exchange_mic",
          "SECURITY_TYP": "instrument_type", "MARKET_SECTOR_DES": "asset_class", "CRNCY": "currency",
          "QUOTE_CRNCY": "price_currency"}


def build_sections(skeleton: Path = SKELETON_FILE) -> dict[str, Any]:
    with Path(skeleton).open(encoding="utf-8", newline="") as f:
        rows = [r for r in csv.DictReader(f) if r["section"] in TABLES]
    sections: list[dict[str, Any]] = []
    for code in TABLES:
        mine = sorted((r for r in rows if r["section"] == code), key=lambda r: int(r["order"]))
        sections.append({"section": code, "title": mine[0]["section_title"], "table": TABLES[code],
                         "fields": [{"mnemonic": r["mnemonic"], "description": r["description"]} for r in mine]})
    columns: list[str] = []
    for s in sections:
        columns += [f["mnemonic"] for f in s["fields"] if f["mnemonic"] not in columns]
    return {"description": "Built by code from fixtures/masters/Bloomberg_SM_Feed.csv (phase 7.37a); do not edit by hand.",
            "provider": PROVIDER, "provider_id": PROVIDER_ID, "sections": sections, "columns": columns,
            "elements": {c: REUSED.get(c, c.lower()) for c in columns}}


@cache
def load_sections() -> dict[str, Any]:
    return json.loads(SECTIONS_FILE.read_text(encoding="utf-8"))


def table_fields(table: str) -> list[str]:
    """The mnemonics a table holds, in section order, each once."""
    out: list[str] = []
    for s in load_sections()["sections"]:
        if s["table"] == table:
            out += [f["mnemonic"] for f in s["fields"] if f["mnemonic"] not in out]
    return out
