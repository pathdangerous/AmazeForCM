# Phase 7.33a: one Python program per feed

Goal (Bhupen): "show me the code" gives one modular Python program per feed instead of a list of SQL files: a function per
column and per rule, rules run in parallel, and every function logs its own failure to an exception table.

Branch `phase-7.33a` from `main` `f3a3874`. **No model call** (the program is a template filled from the engine's own SQL
functions), **no migration**, **no change to how the engine runs a load**.

## Tasks

**T1 One Python program per feed.** `generate_code()` also emits `pipeline/<feed_code>.py`, beside today's files (kept). It is
built from the statements the engine runs (`staging_ddl_sql`, `raw_load_sql`, `curated_sql`, `uncast_sql`,
`duplicate_probe_sql`, `keep_last_sql`, `curated_rows_sql`, each rule's SQL), so code shown = code run. DuckDB in memory; the
only imports are `duckdb` and the standard library. Functions: `setup` (the staging DDL and the load), `curate` (the cast),
`cast_<column>` per mapped column, `duplicate_keys`, `rule_<rule_key>` per approved rule, `main(path)`. The column checks and
the rules run in parallel (`ThreadPoolExecutor`, one DuckDB cursor each). Each function's own error is caught and written as
one row of `exception_log` (function, rule_key, column_name, error, rows_affected, at); the others carry on. `main(path)`
returns rows, flags per rule, the records, the `exception_log` rows and `held` (the reason, or None).

Tests (`tests/test_feed_program.py`): (a) for SYN_EOD_Prices and SYN_Bond_Reference, each variant the engine reads, the
program's records and flags per row equal the engine's for the same configuration; (b) a rule whose SQL fails at run time
gives one `exception_log` row naming it and the other rules still flag their rows; (c) the text parses and imports only
`duckdb` and the standard library.

**T2 The same program for PySpark.** `pipeline/<feed_code>_spark.py`: the same functions over a `SparkSession`, the same
`exception_log`, Spark SQL for the same statements. Text for deployment only; nothing in the platform runs it. Tests:
`ast.parse`; if `pyspark` imports, run on one demo variant and compare as in (a); otherwise skipped, "pyspark not installed".

**T3 Where it shows and what it changes.** The code view lists the two files like the others (`CodeView.tsx` sorts
`Object.keys(files)`: no UI change). The README gains a "Program" section naming the functions. The feed's code SHA-256
changes because files were added: **a feed with a passed pipeline run must run the pipeline again before its next go-live**
(`decide_go_live()` asks for a passed run of the hash it pins). The pipeline's `sql_parse` stage reads only `*.sql` paths
(`core/steps/pipeline.py`, `_sql_parse`) and `rule_check` only `rules/*.sql`: unaffected. The `commit` stage writes every file,
nested paths included (`ports/pipeline/local.py` makes parent folders). The database's hash (0030) orders paths with
`COLLATE "C"`, as Python's `sorted()`. Existing go-lives are unaffected: `configuration_changed()` compares mapping, rule and
transformation ids, not the code hash; a test proves a feed live before this change still loads.

Out of scope: deploying or scheduling the code; GitHub; the engine change for rule errors (7.33b); a UI change.

## Assumptions (none changes scope)

1. **The staging table follows the delivered file.** The engine builds it from the file's own header
   (`Sandbox.load_csv()`), not the profile's, and the load is positional. The program runs `STAGING_DDL` (the text of
   `staging_ddl.sql`) when the file's header is the profile's, and otherwise the same template over the file's header, as the
   engine does. Without this, v2's reordered columns would land in the wrong columns.
2. **The cast is one statement.** The engine casts every mapped column in one `curated_sql()` statement. The program runs that
   statement in `curate()`; each `cast_<column>` is that column's unreadable-value check (`uncast_sql()`), with its cast
   expression in its docstring. One statement per column would make the code shown differ from the code run.
3. **Held files mirror the engine.** A mapped column missing (`mapped_column_missing`), the cast failing
   (`transformation_failed`), a value that does not cast (`values_do_not_cast`) or repeated keys under `hold`
   (`duplicate_keys`) hold the file: the program logs it, runs no rule and returns no records, with `held` set to the engine's
   reason code. A **rule** error does not hold the program (logged, the others run); the engine still fails the load on one
   (`rule_failed`) until 7.33b. So (a) compares records and flags on the variants the engine loads and the held reason on the
   one it holds.
4. **Variants:** v1, v2 and v2_breaking of each feed, read into the canonical CSV the engine reads (`to_canonical()` with the
   feed's intake options). The prices `wrong_sheet` workbook is a sheet-name case step 12 holds before the engine, so it is not
   one.
5. **Configuration for (a) comes from the onboarding, not `tests/configured.py`.** The feed is onboarded through the API on the
   mock up to the Go-live step, as `tests/test_demo_data_scores.py` does (with its `LOT_RULE` for the bonds), so the
   transformations, key policy and rules are the ones the demo really has. `configured.py` writes single items and would need
   every demo column's element chosen by hand. `configured.py` is used for T3's live-feed test. A deviation from the prompt's
   wording; scope unchanged.
6. Waivers (phase 7.14) belong to a scheduled load, not to the configuration or its code: not in the program.
7. The program does not repeat `check_rule_sql()` or the rule time limit (the pipeline's `rule_check` and the go-live have
   checked the rules; the engine keeps both). It does switch external access off before the rules, as the engine does.
8. Function names: the column or rule key lower-cased, every character outside `[a-z0-9_]` turned into `_`, a repeated name
   suffixed `_2`, `_3` (the `cast_` or `rule_` prefix keeps a leading digit legal).
9. `exception_log` has `column_name`, not `column` (a reserved word); `at` is quoted in the DDL (reserved in DuckDB).
10. Spark: rule SQL is DuckDB SQL. The Spark file translates identifier quotes to backticks and the parse_date pattern to
    Spark's `try_to_timestamp` (Spark 3.5 or later); `keep_last` is a DataFrame filter; the staging table is the CSV read as
    text with `_row` in file order. A rule using a DuckDB-only function fails in its own function and lands in `exception_log`.
11. The two templates live in a new module, `core/engine/program.py`; `codegen.py` adds the files. `statements` and
    `always_run` do not change (the engine does not run the program).

## Files

`core/engine/program.py` (new), `core/engine/codegen.py`, `tests/test_feed_program.py` (new), `BUILD_PLAN.md`, `CLAUDE.md`,
`docs/plans/phase-7.33a.md`, `docs/ui-polish.md`.

## Done when

`pytest -q -n 6`, `npm --prefix apps\backend-ui test` and the Playwright operator story pass. One commit on `phase-7.33a`. Do not
merge or push.
