"""Phase 7.42, T3: Bhupen's glossary (Bloomberg_glossary.xlsx) as a glossary upload in the 7.19 format.

    python -m fixtures.bbg.make_glossary_upload        (from the repository root; writes bbg_glossary_upload.csv)

For each of his rows, in his order: the existing element the mapping agent's name and alias lookup finds (a candidate
scoring 1.0 against his column name, core/steps/candidates.py) keeps its key, name, domain and data type; the definition is
his description, and his column name is added as an alias when no phrase of the element has its words. The data type is
the file's when the element's does not fit the column (plan assumption A7: id_bb_sec_num_src and id_common hold text). A
row no element fits gets a new key (his column name in lower case), domain security_master and the file's data type. His
repeated rows are kept (the upload labels them duplicate_in_file). Deterministic: the same inputs write the same bytes.
"""

from __future__ import annotations

import csv
import io
import tempfile
from pathlib import Path

import openpyxl

from core.intake.canonical import canonical_csv
from core.intake.xlsx_reader import read_xlsx_bytes
from core.seed import load_seed_elements
from core.steps.candidates import alias_of, candidate_list, phrases, type_family, type_fits
from core.steps.matching import words
from core.steps.profiling import profile_csv

HERE = Path(__file__).resolve().parent
GLOSSARY = HERE / "Bloomberg_glossary.xlsx"
SECURITY_MASTER = HERE / "BBG_Security_master.xlsx"
OUT = HERE / "bbg_glossary_upload.csv"
COLUMNS = ("key", "name", "domain", "data_type", "definition", "aliases")


class _Element:
    def __init__(self, values: dict) -> None:
        self.key, self.name, self.domain = values["key"], values["name"], values["domain"]
        self.data_type, self.definition = values["data_type"], values["definition"]
        self.aliases = list(values.get("aliases", []))


def _his_rows() -> list[tuple[str, str]]:
    workbook = openpyxl.load_workbook(GLOSSARY, read_only=True)
    try:
        rows = list(workbook.worksheets[0].iter_rows(values_only=True))[1:]  # the header is "Coloumn name ", "Description"
    finally:
        workbook.close()
    return [(str(name).strip(), str(description or "").strip()) for name, description in rows if name]


def _column_types() -> dict[str, str]:
    table, _ = read_xlsx_bytes(SECURITY_MASTER.read_bytes(), original_name=SECURITY_MASTER.name)
    with tempfile.TemporaryDirectory(prefix="bbg-glossary-") as folder:
        path = Path(folder) / "v1.csv"
        path.write_bytes(canonical_csv(table))
        return {c.name: c.type for c in profile_csv(path).columns}


def rows() -> list[dict[str, str]]:
    elements = [_Element(e) for e in load_seed_elements()]
    types = _column_types()
    out = []
    for column, description in _his_rows():
        column_type = types.get(column)
        file_type = type_family(column_type) if column_type else "string"
        exact = [c for c in candidate_list(column, column_type, elements) if c.score == 1.0]
        found = next((e for e in elements if exact and e.key == exact[0].key), None)
        if found is None:
            out.append({"key": column.lower(), "name": column.replace("_", " ").capitalize(), "domain": "security_master",
                        "data_type": file_type or "string", "definition": description, "aliases": ""})
            continue
        aliases = list(found.aliases)
        if words(column) not in phrases(found) and alias_of(column) not in aliases:
            aliases.append(alias_of(column))
        data_type = found.data_type if type_fits(column_type, found.data_type) else (file_type or found.data_type)
        out.append({"key": found.key, "name": found.name, "domain": found.domain, "data_type": data_type,
                    "definition": description, "aliases": ";".join(aliases)})
    return out


def content() -> bytes:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows())
    return buffer.getvalue().encode("utf-8")


if __name__ == "__main__":
    OUT.write_bytes(content())
    print(f"wrote {OUT.relative_to(HERE.parent.parent)}")
