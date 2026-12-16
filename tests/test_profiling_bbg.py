"""Phase 7.42, T1: two profile issues found by code on Bhupen's security master (fixtures/bbg/BBG_Security_master.xlsx).

repeated_column: a column clean_header() renamed (X_2) whose every value equals X's. length_outlier: a text column where at
least 95% of the non-empty values share one length and some do not; the rows are named (1-based data rows).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from core.domain.profiling import FileColumn, issues_of
from core.intake.canonical import canonical_csv
from core.intake.xlsx_reader import read_xlsx_bytes
from core.steps.profiling import profile_csv
from ports.llm.mock_rules import profiler

BBG = Path(__file__).resolve().parent.parent / "fixtures" / "bbg" / "BBG_Security_master.xlsx"


@pytest.fixture(scope="module")
def bbg(tmp_path_factory):
    table, _ = read_xlsx_bytes(BBG.read_bytes(), original_name=BBG.name)
    path = tmp_path_factory.mktemp("bbg") / "bbg.csv"
    path.write_bytes(canonical_csv(table))
    return profile_csv(path)


def _of(profile, kind):
    return [i for i in profile.issues if i.kind == kind]


def test_the_two_repeated_columns(bbg):
    found = _of(bbg, "repeated_column")
    assert [(i.columns, i.count) for i in found] == [
        (["ID_BB_COMPANY_2", "ID_BB_COMPANY"], 200), (["ID_MIC_PRIM_EXCH_2", "ID_MIC_PRIM_EXCH"], 200)]
    assert "ID_BB_COMPANY" in found[0].detail
    assert {c.name: c.repeats for c in bbg.columns if c.repeats} == {
        "ID_BB_COMPANY_2": "ID_BB_COMPANY", "ID_MIC_PRIM_EXCH_2": "ID_MIC_PRIM_EXCH"}


def test_the_three_length_outliers_name_their_rows(bbg):
    found = {i.columns[0]: i for i in _of(bbg, "length_outlier")}
    assert sorted(found) == ["ID_BB_GLOBAL", "ID_CUSIP", "ID_ISIN"]
    columns = {c.name: c for c in bbg.columns}
    assert (columns["ID_ISIN"].usual_length, columns["ID_ISIN"].length_outlier_rows) == (12, [32])
    assert (columns["ID_CUSIP"].usual_length, columns["ID_CUSIP"].length_outlier_rows) == (9, [75])
    assert (columns["ID_BB_GLOBAL"].usual_length, columns["ID_BB_GLOBAL"].length_outlier_rows) == (12, [122, 156])
    assert found["ID_BB_GLOBAL"].count == 2
    assert "rows 122, 156" in found["ID_BB_GLOBAL"].detail and "12 characters" in found["ID_BB_GLOBAL"].detail
    assert "row 32" in found["ID_ISIN"].detail


def test_a_renamed_column_that_differs_in_one_row_is_not_repeated(tmp_path):
    path = tmp_path / "f.csv"
    path.write_text("A,B,A_2\nx1,1,x1\nx2,2,x2\nx3,3,other\n", encoding="utf-8")
    profile = profile_csv(path)
    assert _of(profile, "repeated_column") == []
    path.write_text("A,B,A_2\nx1,1,x1\n,2,\nx3,3,x3\n", encoding="utf-8")  # an empty cell equals an empty cell
    assert [i.columns for i in _of(profile_csv(path), "repeated_column")] == [["A_2", "A"]]


def test_below_95_percent_or_a_number_column_is_no_outlier(tmp_path):
    path = tmp_path / "f.csv"
    rows = ["ABCD"] * 18 + ["ABC", "AB"]  # 90% share one length
    numbers = ["1234"] * 19 + ["12"]  # read as a number: not checked
    path.write_text("CODE,N\n" + "".join(f"{c},{n}\n" for c, n in zip(rows, numbers)), encoding="utf-8")
    assert _of(profile_csv(path), "length_outlier") == []
    path.write_text("CODE\n" + "ABCD\n" * 19 + "ABC\n", encoding="utf-8")  # 95%
    [issue] = _of(profile_csv(path), "length_outlier")
    assert (issue.columns, issue.count) == (["CODE"], 1) and "row 20" in issue.detail


def test_old_stored_columns_load_with_no_new_issue():
    column = FileColumn(name="X", type="VARCHAR", null_count=0, null_rate=0.0, distinct_count=3)
    assert (column.repeats, column.usual_length, column.length_outlier_rows) == (None, None, [])
    assert issues_of(3, [column]) == []


def test_the_mock_profiler_leaves_a_repeated_column_out_and_proposes_a_rule_for_an_outlier(bbg):
    out = profiler({"outcome": "profiled", "coverage": [], "spec": {"columns": {}}, "columns": [],
                    "issues": [i.model_dump() for i in bbg.issues]})
    left_out = [a for a in out["actions"] if a["action"] == "exclude_column"]
    assert [(a["columns"], a["applied_by"]) for a in left_out] == [
        (["ID_BB_COMPANY_2"], "manual"), (["ID_MIC_PRIM_EXCH_2"], "manual")]
    rules = [a["columns"] for a in out["actions"] if a["action"] == "add_rule"]
    assert ["ID_BB_GLOBAL"] in rules and ["ID_ISIN"] in rules and ["ID_CUSIP"] in rules
    assert "ID_BB_COMPANY_2 repeats ID_BB_COMPANY" in out["summary"]
