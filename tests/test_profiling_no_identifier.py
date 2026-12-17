"""Phase 7.42c: the profile flags rows with no ISIN, CUSIP or CINS (the same rows 7.42b's rule one_identifier flags).

The identifier columns are found by name; the profiler counts, with DuckDB over the raw text, the rows where every one of them is
blank, and stores the fact on the first of those columns. issues_of() words it. No model is involved.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from core.domain.profiling import MAX_OUTLIER_ROWS, FileColumn, issues_of
from core.intake.canonical import canonical_csv
from core.intake.xlsx_reader import read_xlsx_bytes
from core.steps.profiling import profile_csv
from ports.llm.mock_rules import profiler

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "bbg"
ROWS_WITHOUT_CODE = [12, 17, 35, 38, 53, 54, 55, 57, 79, 93, 97, 103, 107, 108, 138, 141, 159, 160, 162, 174, 180, 186, 199]
DEFAULTS = ([], [], 0)


def profile_text(tmp_path, text: str):
    path = tmp_path / "f.csv"
    path.write_text(text, encoding="utf-8")
    return profile_csv(path)


def fact(column: FileColumn):
    return column.no_code_columns, column.no_code_rows, column.no_code_count


def of_xlsx(tmp_path_factory, name: str):
    table, _ = read_xlsx_bytes((FIXTURES / name).read_bytes(), original_name=name)
    path = tmp_path_factory.mktemp("bbg") / "bbg.csv"
    path.write_bytes(canonical_csv(table))
    return profile_csv(path)


# ---------------------------------------------------------------- T1: the fact


def test_rows_where_every_identifier_is_blank_are_counted(tmp_path):
    profile = profile_text(tmp_path, 'isin,cusip,cins,name\nA1,,,a\n,,,b\nC3,c3,,c\n,"  ",,d\n,,K5,e\n')
    by_name = {c.name: c for c in profile.columns}
    assert fact(by_name["isin"]) == (["isin", "cusip", "cins"], [2, 4], 2)
    assert [fact(by_name[n]) for n in ("cusip", "cins", "name")] == [DEFAULTS] * 3


def test_a_row_with_only_cins_or_a_placeholder_is_not_counted(tmp_path):
    profile = profile_text(tmp_path, "isin,cusip,cins\n,,K1\nN/A,,\n,,\n")
    assert fact(profile.columns[0]) == (["isin", "cusip", "cins"], [3], 1)  # N/A is not blank: row 2 is out


def test_one_identifier_column_gives_no_fact_and_two_give_the_fact_over_those_two(tmp_path):
    assert fact(profile_text(tmp_path, "isin,name\n,a\nX,b\n").columns[0]) == DEFAULTS
    profile = profile_text(tmp_path, "ID_ISIN,ID_CUSIP,name\n,,a\nX,,b\n")
    assert fact(profile.columns[0]) == (["ID_ISIN", "ID_CUSIP"], [1], 1)


@pytest.mark.parametrize("header,other,found", [("ID_ISIN", "cins", True), ("isin", "cins", True), ("Id_Cusip", "cins", True),
                                                ("ID_CINS", "isin", True), ("ISIN2", "cins", False),
                                                ("ID_ISIN_OLD", "cins", False)])
def test_the_names_that_count(tmp_path, header, other, found):
    profile = profile_text(tmp_path, f"{header},{other}\n,\nX,\n")  # a name that does not count leaves one code: no fact
    assert (fact(profile.columns[0]) != DEFAULTS) is found


def test_the_first_column_with_a_code_counts(tmp_path):
    profile = profile_text(tmp_path, "ID_ISIN,isin,cusip\n,,\nX,,\n")
    assert fact(profile.columns[0]) == (["ID_ISIN", "cusip"], [1], 1)
    assert fact(profile.columns[1]) == DEFAULTS


def test_the_rows_are_cut_at_the_cap_and_the_count_is_all_of_them(tmp_path):
    profile = profile_text(tmp_path, "isin,cusip\n" + ",\n" * (MAX_OUTLIER_ROWS + 5))
    column = profile.columns[0]
    assert column.no_code_rows == list(range(1, MAX_OUTLIER_ROWS + 1)) and column.no_code_count == MAX_OUTLIER_ROWS + 5


@pytest.mark.parametrize("name", ["BBG_Security_master.xlsx", "BBG_Security_master_v2.xlsx"])
def test_bhupens_file_has_23_rows_with_no_code(tmp_path_factory, name):
    profile = of_xlsx(tmp_path_factory, name)
    holder = next(c for c in profile.columns if c.no_code_count)
    assert holder.name == "ID_ISIN"
    assert fact(holder) == (["ID_ISIN", "ID_CUSIP", "ID_CINS"], ROWS_WITHOUT_CODE[:MAX_OUTLIER_ROWS], 23)
    assert [c.name for c in profile.columns if c.no_code_count] == ["ID_ISIN"]


def test_a_stored_column_without_the_new_fields_loads_with_defaults():
    column = FileColumn.model_validate({"name": "X", "type": "VARCHAR", "null_count": 0, "null_rate": 0.0, "distinct_count": 3})
    assert fact(column) == DEFAULTS


# ---------------------------------------------------------------- T2: the issue and its words


def column(names: list[str], rows: list[int], count: int) -> list[FileColumn]:
    first = FileColumn(name=names[0], type="VARCHAR", null_count=0, null_rate=0.0, distinct_count=5,
                       no_code_columns=names, no_code_rows=rows, no_code_count=count)
    return [first, FileColumn(name="name", type="VARCHAR", null_count=0, null_rate=0.0, distinct_count=5)]


def only(columns: list[FileColumn], rows: int = 100):
    [issue] = [i for i in issues_of(rows, columns) if i.kind == "no_identifier"]
    return issue


def test_three_codes_and_more_rows_than_listed():
    issue = only(column(["ID_ISIN", "ID_CUSIP", "ID_CINS"], ROWS_WITHOUT_CODE[:MAX_OUTLIER_ROWS], 23))
    assert (issue.columns, issue.count) == (["ID_ISIN", "ID_CUSIP", "ID_CINS"], 23)
    assert issue.detail == ("23 rows have no ISIN, CUSIP or CINS: rows " + ", ".join(map(str, ROWS_WITHOUT_CODE[:20])) + " and 3 more.")


def test_two_codes_in_the_order_isin_cusip_cins():
    assert only(column(["cins", "ID_ISIN"], [4, 9], 2)).detail == "2 rows have no ISIN or CINS: rows 4, 9."
    assert only(column(["Cusip", "isin"], [4, 9], 2)).detail == "2 rows have no ISIN or CUSIP: rows 4, 9."


def test_one_row():
    assert only(column(["isin", "cusip"], [7], 1)).detail == "1 row has no ISIN or CUSIP: row 7."


def test_the_issue_follows_the_columns_own_issues_and_an_empty_column_can_carry_it():
    flagged = column(["isin", "cusip"], [3], 1)
    flagged[0] = flagged[0].model_copy(update={"constant": True, "samples": ["X"]})
    assert [i.kind for i in issues_of(10, flagged)] == ["constant", "no_identifier"]
    empty = flagged[0].model_copy(update={"constant": False, "all_empty": True})
    assert [i.kind for i in issues_of(10, [empty])] == ["all_empty", "no_identifier"]


def test_no_fact_no_issue():
    assert issues_of(3, [FileColumn(name="isin", type="VARCHAR", null_count=0, null_rate=0.0, distinct_count=3)]) == []


def test_bhupens_issues_hold_one_no_identifier_and_the_7_42_issues_are_unchanged(tmp_path_factory):
    profile = of_xlsx(tmp_path_factory, "BBG_Security_master.xlsx")
    kinds = [i.kind for i in profile.issues]
    assert kinds.count("no_identifier") == 1
    [issue] = [i for i in profile.issues if i.kind == "no_identifier"]
    assert (issue.columns, issue.count) == (["ID_ISIN", "ID_CUSIP", "ID_CINS"], 23)
    assert kinds.count("repeated_column") == 2 and kinds.count("length_outlier") == 3  # the four rows, in three columns
    assert kinds.count("constant") >= 1
    stripped = [c.model_copy(update={"no_code_columns": [], "no_code_rows": [], "no_code_count": 0}) for c in profile.columns]
    assert [i for i in profile.issues if i.kind != "no_identifier"] == issues_of(profile.row_count, stripped)


def test_the_mock_profiler_says_it_once_and_proposes_nothing_for_it(tmp_path_factory):
    profile = of_xlsx(tmp_path_factory, "BBG_Security_master.xlsx")
    data = {"outcome": "profiled", "coverage": [], "spec": {"columns": {}}, "columns": [],
            "issues": [i.model_dump() for i in profile.issues]}
    out = profiler(data)
    detail = next(i.detail for i in profile.issues if i.kind == "no_identifier")
    assert out["summary"].count(detail) == 1
    with_it = {a["action"] for a in out["actions"]}
    without = profiler({**data, "issues": [i for i in data["issues"] if i["kind"] != "no_identifier"]})
    assert out["actions"] == without["actions"] and with_it  # no action comes from this issue
