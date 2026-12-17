# Phase 7.42c: the profile flags rows with no ISIN, CUSIP or CINS

Branch `phase-7.42c` from `main` (head `2450fec`). **No migration, no model call, no new prompt version, no new action or rule.**
7.42b's rule `one_identifier` is unchanged; this phase makes the Profile page show the same 23 rows of
`BBG_Security_master.xlsx` (data rows 12, 17, 35, 38, 53, 54, 55, 57, 79, 93, 97, 103, 107, 108, 138, 141, 159, 160, 162,
174, 180, 186, 199).

## Assumptions

| # | Assumption |
|---|---|
| A1 | An identifier column is found **by name**: upper-case, remove one leading `ID_`, remove every character that is not a letter or digit; the result is exactly `ISIN`, `CUSIP` or `CINS`. First column in file order wins per code. The rule lives in one function, `identifier_code()` in `core/domain/profiling.py`, used by the profiler and by `issues_of()` (to name the codes in the detail). |
| A2 | The fact needs **at least two** of the three codes in the file. Blank = null or only spaces after trim, on the raw text (table `r`); `N/A` is not blank. |
| A3 | The fact is stored on the first identifier column in file order: `no_code_columns`, `no_code_rows` (at most `MAX_OUTLIER_ROWS`), `no_code_count`. Defaults keep stored profiles loading; columns are JSON, so no migration. |
| A4 | `issues_of()` emits `no_identifier` after that column's own issues. The per-column body had `continue` in its all-empty branches; they become `if/elif/else` so an all-empty column can still carry the fact. |
| A5 | The mock profiler words the issue with its own detail text (the column list is three columns, so "Column <first>: <detail>" would mislead). `_profile_actions` is an `if/elif` chain with no `else`: `no_identifier` is mapped to nothing there. Any issue still moves a `meets` to `meets_with_gaps`, as every issue does today. |
| A6 | The plan says "the four length outliers" on the BBG file: the profile has three `length_outlier` issues (ID_ISIN row 32, ID_CUSIP row 75, ID_BB_GLOBAL rows 122 and 156): four rows. The test asserts those three issues. |

## Tasks

- **T1** `FileColumn` fields, `identifier_code()`, the DuckDB count in `core/steps/profiling.py`. Tests: `tests/test_profiling_no_identifier.py`.
- **T2** `IssueKind` + `issues_of()` + mock profiler wording + UI (`ISSUE_WORDS`, `ProfileIssue` kind). Tests: same file, `ProfilePanel.test.tsx`.
- **T3** `e2e/tests/bbg_story.spec.ts`: the profile step asserts "No identifier", "ID_ISIN", "23".
- **T4** Run the targeted tests; list every expectation changed only by the new issue.

Out of scope: glossary-based recognition, SEDOL/FIGI, blanks in other columns, any change to `one_identifier`, scores or the threshold.
