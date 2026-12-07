"""Phase 7.37c, T1 (plan docs/plans/phase-7.37c.md, 1 to 6): SYN_RFT_Security_Master_v1, the second provider's file.

scripts/make_demo_data.py builds it after the Bloomberg files, from Bloomberg v1, with a seed of its own; the result is the
committed reference (fixtures/masters/), byte for byte, and its manifest. Every column maps to the element the plan names:
the same concept as the Bloomberg file reads the same element; the Refinitiv-only fields have elements of their own."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import duckdb
import pytest

from core.domain.glossary import GlossaryElementDraft
from core.seed import load_seed_elements
from core.steps.candidates import candidate_list
from ports.llm.mock_rules import mapping

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "make_demo_data.py"
NAME = "SYN_RFT_Security_Master_v1.csv"
MANIFEST = "SYN_RFT_Security_Master_v1_manifest.json"
REFERENCE = ROOT / "fixtures" / "masters"
# Plan, 1 to 3: the element each column reads.
ELEMENTS = {
    "RIC": "ric", "PERM_ID": "perm_id", "ISSUER_PERM_ID": "issuer_perm_id", "ISIN": "isin", "CUSIP": "cusip",
    "SEDOL": "sedol", "MIC": "exchange_mic", "TICKER": "ticker", "COMMON_NAME": "name", "ORG_NAME": "long_comp_name",
    "LEI": "issuer_lei", "CURRENCY": "currency", "EXCHANGE_COUNTRY": "country", "COUNTRY_OF_INC": "cntry_of_incorporation",
    "INSTRUMENT_TYPE": "instrument_type", "ASSET_CATEGORY": "asset_class", "GICS_SECTOR": "gics_sector_name",
    "TRBC_ECONOMIC_SECTOR": "trbc_economic_sector", "TRBC_INDUSTRY": "trbc_industry", "SHARES_OUTSTANDING": "eqy_sh_out",
    "FREE_FLOAT_PCT": "eqy_free_float_pct", "MARKET_CAP": "market_cap", "DIVIDEND_YIELD": "eqy_dvd_yld_ind",
    "BETA": "eqy_beta", "AS_OF_DATE": "price_date",
}


@pytest.fixture(scope="module")
def folder(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("demo")
    subprocess.run([sys.executable, str(SCRIPT), str(out)], check=True, capture_output=True)
    return out


def test_the_generated_file_is_the_committed_reference_byte_for_byte(folder):
    assert (folder / NAME).read_bytes() == (REFERENCE / NAME).read_bytes()


def test_its_manifest_and_counts_are_the_committed_ones(folder):
    made = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    kept = json.loads((REFERENCE / MANIFEST).read_text(encoding="utf-8"))
    assert made == kept
    counts = kept["counts"]
    assert (counts["rows"], counts["matched"], counts["rft_only"], counts["bbg_only"]) == (100, 88, 10, 10)
    kinds = [r["kind"] for r in made["rows"]]
    assert {k: kinds.count(k) for k in set(kinds)} == {"matched": 88, "invalid_isin_matches_by_sedol": 1,
                                                        "conflict_isin_vs_sedol": 1, "rft_only": 10}


def test_every_refinitiv_column_maps_to_the_element_the_plan_names(folder):
    glossary = [GlossaryElementDraft(**{k: e[k] for k in ("key", "name", "domain", "data_type", "definition", "aliases")})
                for e in load_seed_elements()]
    described = duckdb.sql(f"DESCRIBE SELECT * FROM read_csv('{(folder / NAME).as_posix()}')").fetchall()
    types = {name: type_ for name, type_, *_ in described}
    assert list(types) == list(ELEMENTS)
    columns = [{"name": c, "candidates": [x.model_dump() for x in candidate_list(c, t, glossary)]} for c, t in types.items()]
    answers = {a["column"]: a["elements"] for a in mapping({"columns": columns})["answers"]}
    assert answers == {c: [e] for c, e in ELEMENTS.items()}
