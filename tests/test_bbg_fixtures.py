"""Phase 7.42, T3: the two generated fixtures of Bhupen's demo (fixtures/bbg/make_glossary_upload.py, make_v2.py).

Each script is deterministic and its output is committed: the test runs the script in memory and compares the bytes.
"""

from __future__ import annotations

import io
import uuid
import zipfile
from collections import Counter
from datetime import UTC, datetime

import openpyxl

from core.domain.glossary import GlossaryElement
from core.seed import load_seed_elements
from core.steps.glossary_upload import label_rows, read_glossary_file
from fixtures.bbg import make_glossary_upload, make_v2


def _seed() -> list[GlossaryElement]:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    return [GlossaryElement(id=uuid.uuid4(), created_at=now, version=1, created_by="seed", proposal_id=None,
                            **{"aliases": [], **e}) for e in load_seed_elements()]


def test_the_glossary_upload_has_no_invalid_row_and_no_alias_conflict():
    data = make_glossary_upload.OUT.read_bytes()
    assert data == make_glossary_upload.content()  # the committed file is the script's
    rows = read_glossary_file(data, filename=make_glossary_upload.OUT.name, max_bytes=1_000_000)
    labels = label_rows(rows, _seed(), pending_keys=set(), uses={})
    counts = Counter(r.label for r in labels)
    assert len(labels) == 53
    assert counts["invalid"] == 0 and counts["alias_conflict"] == 0
    assert [r.key for r in labels if r.label == "duplicate_in_file"] == ["id_bb_company", "exchange_mic"]
    by_key = {r.key: r for r in labels if r.label in ("new", "update")}
    assert by_key["figi"].element["definition"].startswith("Financial Instrument Global Identifier (FIGI)")
    assert by_key["figi"].element["data_type"] == "string"
    assert (by_key["id_common"].element["data_type"], by_key["id_bb_sec_num_src"].element["data_type"]) == (
        "string", "string")  # plan assumption A7: the file holds text
    assert by_key["id_bb_company"].element["data_type"] == "integer"  # a fitting type is kept


def test_v2_is_v1_with_its_four_changes():
    data = make_v2.OUT.read_bytes()
    # entry by entry: the compressed bytes of a zip depend on the zlib build (zlib-ng on Windows), the entries do not
    with zipfile.ZipFile(io.BytesIO(data)) as committed, zipfile.ZipFile(io.BytesIO(make_v2.content())) as made:
        assert committed.namelist() == made.namelist()
        assert all(committed.read(n) == made.read(n) for n in committed.namelist())
    v1 = [list(r) for r in openpyxl.load_workbook(make_v2.V1)["Sheet1"].iter_rows(values_only=True)]
    book = openpyxl.load_workbook(make_v2.OUT)
    assert book.sheetnames == ["Sheet1"]
    v2 = [list(r) for r in book["Sheet1"].iter_rows(values_only=True)]
    header = v2[0]
    assert header == [*v1[0], "ID_BB_GLOBAL_SHARE_CLASS_LEVEL"] and len(v2) == 201
    col = header.index
    figis = [r[-1] for r in v2[1:]]
    assert len(set(figis)) == 200 and not set(figis) & {r[0] for r in v1[1:]}
    assert all(len(f) == 12 and f.startswith("BBG") and make_v2.figi_check(f[:11]) == f[11] for f in figis)
    assert {r[col("MARKET_SECTOR")] for r in v2[1:]} == {"Equity"}
    usd = [n for n, r in enumerate(v2[1:], 1) if r[col("QUOTE_CRNCY")] == "USd"]
    assert len(usd) == 24 and not set(usd) & {32, 75, 122, 156}
    parse = col("PARSEKYABLE_DES")
    assert (v2[100][parse], v2[180][parse]) == (v1[99][parse], v1[179][parse])
    changed = {(n, h) for n, (a, b) in enumerate(zip(v1[1:], v2[1:]), 1) for h, x, y in zip(v1[0], a, b) if x != y}
    assert {h for _, h in changed} == {"MARKET_SECTOR", "QUOTE_CRNCY", "PARSEKYABLE_DES"}
    assert len([1 for _, h in changed if h == "PARSEKYABLE_DES"]) == 2
