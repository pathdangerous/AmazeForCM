"""Phase 7.42, T3: the next day's security master (BBG_Security_master_v2.xlsx) from Bhupen's file.

    python -m fixtures.bbg.make_v2        (from the repository root; writes BBG_Security_master_v2.xlsx)

Sheet1 of v1, the same 200 rows and 53 columns, plus (plan assumption A9):
(a) a new last column ID_BB_GLOBAL_SHARE_CLASS_LEVEL, a valid FIGI per row (BBG, 8 characters from a seeded generator, the
    FIGI check digit), all distinct and none in v1's ID_BB_GLOBAL;
(b) MARKET_SECTOR the text "Equity" instead of the number 2;
(c) QUOTE_CRNCY "USd" on USD_ROWS (24 rows: 6, 14, ..., 190; none of v1's four error rows);
(d) PARSEKYABLE_DES of row 100 copied from row 99, and of row 180 from row 179.
Rows are data rows, 1-based. Deterministic: every timestamp in the workbook and its zip is fixed, so the same inputs write
the same bytes.
"""

from __future__ import annotations

import io
import random
import re
import zipfile
from datetime import datetime
from pathlib import Path

import openpyxl

HERE = Path(__file__).resolve().parent
V1 = HERE / "BBG_Security_master.xlsx"
OUT = HERE / "BBG_Security_master_v2.xlsx"
NEW_COLUMN = "ID_BB_GLOBAL_SHARE_CLASS_LEVEL"
USD_ROWS = tuple(range(6, 191, 8))
COPIED = ((99, 100), (179, 180))  # (from, to)
SEED = 742
FIXED = datetime(2026, 12, 16, 0, 0, 0)
_FIGI_CHARACTERS = "0123456789BCDFGHJKLMNPQRSTVWXYZ"  # digits and consonants


def figi_check(first_eleven: str) -> str:
    """The FIGI check character: each character's value (a digit itself, a letter A=10 ... Z=35), every second one
    doubled, the digits of all summed; (10 - sum mod 10) mod 10."""
    total = 0
    for i, ch in enumerate(first_eleven):
        value = int(ch) if ch.isdigit() else ord(ch) - 55
        total += sum(int(d) for d in str(value * 2 if i % 2 else value))
    return str((10 - total % 10) % 10)


def share_class_figis(count: int, taken: set[str]) -> list[str]:
    rng = random.Random(SEED)
    out: list[str] = []
    while len(out) < count:
        body = "BBG" + "".join(rng.choice(_FIGI_CHARACTERS) for _ in range(8))
        figi = body + figi_check(body)
        if figi not in taken and figi not in out:
            out.append(figi)
    return out


def _deterministic(data: bytes) -> bytes:
    """The workbook's zip again, every entry dated FIXED, and the document's own dates FIXED."""
    stamp = FIXED.strftime("%Y-%m-%dT%H:%M:%SZ")
    source, target = zipfile.ZipFile(io.BytesIO(data)), io.BytesIO()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as out:
        for info in source.infolist():
            content = source.read(info.filename)
            if info.filename == "docProps/core.xml":
                content = re.sub(rb"(<dcterms:(created|modified)[^>]*>)[^<]*", lambda m: m.group(1) + stamp.encode(),
                                 content)
            entry = zipfile.ZipInfo(info.filename, date_time=FIXED.timetuple()[:6])
            entry.compress_type = zipfile.ZIP_DEFLATED
            out.writestr(entry, content)
    return target.getvalue()


def content() -> bytes:
    source = openpyxl.load_workbook(V1)
    rows = [list(r) for r in source["Sheet1"].iter_rows(values_only=True)]
    source.close()
    header, data = rows[0], rows[1:]
    sector, quote, parse = header.index("MARKET_SECTOR"), header.index("QUOTE_CRNCY"), header.index("PARSEKYABLE_DES")
    for row in data:
        row[sector] = "Equity"
    for n in USD_ROWS:
        data[n - 1][quote] = "USd"
    for frm, to in COPIED:
        data[to - 1][parse] = data[frm - 1][parse]
    figis = share_class_figis(len(data), {str(r[header.index("ID_BB_GLOBAL")]) for r in data})
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Sheet1"
    sheet.append([*header, NEW_COLUMN])
    for row, figi in zip(data, figis):
        sheet.append([*row, figi])
    workbook.properties.creator = "Amaze fixtures (phase 7.42)"
    workbook.properties.created = workbook.properties.modified = FIXED
    buffer = io.BytesIO()
    workbook.save(buffer)
    return _deterministic(buffer.getvalue())


if __name__ == "__main__":
    OUT.write_bytes(content())
    print(f"wrote {OUT.relative_to(HERE.parent.parent)}")
