# Phase 7.42 — Bhupen's security master as the demo data

Branch `phase-7.42` from `a01a2ab` (Phase 7.41 and Bhupen's fixtures, now `origin/main`). Goal: Bhupen's own file
(`fixtures/bbg/BBG_Security_master.xlsx`, 200 US-listed equities x 53 Bloomberg columns) becomes a second demo story beside
the old one. The profile names the file's repeated columns and its identifier-length errors, the rule offers fit a
security master, two generated fixtures make the glossary upload and the next day's file, the UI shows names instead of dev
ids, and a three-part Playwright story walks the operator, the exception manager and the consumer through it. The old demo
story, its fixtures and its tests are unchanged. **No migration** (the head stays `0061`). No AI provider or model is
added; the mock provider learns the new steps.

## 1. What was read first

- `CLAUDE.md`, `replit.md`, `docs/plans/phase-7.41.md` (format), the prompt.
- Bhupen's files: `BBG_Security_master.xlsx` (Sheet1, SEC_Source, Notes), `Bloomberg_glossary.xlsx`,
  `Security_Master_DQ_Rules.docx` (HR-01 to BR-15).
- Code: `core/steps/profiling.py`, `core/domain/profiling.py`, `core/intake/xlsx_reader.py` (`clean_header`, `_cell`),
  `core/steps/rule_candidates.py`, `core/steps/s09_rules.py` (`rules_input`, the back-test, `MAX_SHARE`),
  `core/steps/s06_map.py` (`decide_mapping`, excluded columns), `core/steps/s02_profile.py` (`excluded_by_actions`),
  `core/steps/candidates.py` (`score`, `type_fits`), `core/steps/glossary_upload.py` (labels), `core/steps/s15_certify.py`,
  `core/engine/rule_compile.py`, `core/steps/rule_describe.py`, `ports/llm/mock_rules.py` (profiler, mapping,
  rule_recommender, rule_builder, exception_fix, defect_drafter, query_builder).
- UI: `ItemCard.tsx`, `ScheduleSection.tsx`, `ExceptionsSection.tsx`, `ExceptionManagerView.tsx`, `ConflictsView.tsx`,
  `StakeholdersPanel.tsx`, `SlaPanel.tsx`, `GlossaryView.tsx`, `GlossaryUploads.tsx` and their tests.
- Tests and e2e: `tests/test_demo_data_scores.py` (the real-API onboarding harness), `tests/test_profiling.py`,
  `tests/test_rule_candidates.py`, `tests/test_source_catalogue.py`, `tests/test_glossary_seed.py`,
  `tests/test_demo_seed.py`, `e2e/tests/demo_story.spec.ts`, `e2e/operator_flow.ts`, `e2e/playwright*.config.ts`,
  `e2e/prepare.py`, `e2e/serve_api.py`.

Facts measured on Sheet1 before planning (row n = the n-th data row): FIGI 12 characters except rows 122 (10) and 156 (9);
ISIN 12 except row 32 (11), 32 blank; CUSIP 9 except row 75 (8: Excel kept the number 32095101), 23 blank; SEDOL1 always
7; LEI always 20. ID_BB_COMPANY_2 and ID_MIC_PRIM_EXCH_2 equal the originals on all 200 rows. COUNTRY is blank on 3 rows.
FIGI, ID_BB_UNIQUE, PARSEKYABLE_DES are unique; ISIN and CUSIP are unique among non-blank values. Information Technology
on NASDAQ GS: 27 rows; on New York: 12. An onboarding of v1 on the mock today (scratch run) stops at Mapping: the two
repeated columns are proposed for elements their originals take (409), ID_BB_SEC_NUM_SRC ("SEC EDGAR", text) is proposed
for `id_bb_sec_num_des` because its own element is typed integer, ID_COMMON (9-character text with leading zeros) has no
candidate for the same reason, and the rule offers are 45 `present` and 4 `not_negative` rules.

## 2. Assumptions the prompt leaves open

None of these changes the scope; each is the smallest reading of the prompt.

| # | Assumption |
|---|---|
| A1 | **repeated_column** is found from the column names: a column whose name is `X_<n>` (what `clean_header()` makes of a repeated header) where `X` is an earlier column and every row's raw text equals `X`'s (nulls equal). `FileColumn.repeats` (default `None`) holds `X`. The issue's columns are `[X_n, X]`; count = rows. |
| A2 | **length_outlier**: a VARCHAR column (by DuckDB's type; raw text) with at least 2 non-empty values, where one length holds at least 95% of the non-empty values and at least one value has another length. `FileColumn.usual_length` and `FileColumn.length_outlier_rows` (1-based data rows, at most 20 kept) hold it; count = the outliers. A column typed as a number is not checked (its text length is not an identifier's). The new fields default, so stored profiles still load. |
| A3 | **The profiler's actions** (mock): repeated_column proposes `exclude_column` on the repeated column (`applied_by: manual`), the existing "leave it out" that Mapping already honours (`excluded_by_actions`), so the column gets no mapping proposal; length_outlier proposes `add_rule` (manual), as `constant` does. The ProfilerAgent's prompt is unchanged: the actions come from code facts the input already carries. |
| A4 | **fixed_length** offers: figi 12, isin 12, cusip 9, sedol 7, issuer_lei 20 (the glossary keys for FIGI, ISIN, CUSIP, SEDOL, LEI); SQL `length(x) <> n` with `x IS NOT NULL`. |
| A5 | **one_row_per** (feed offers): one rule per mapped identifier among figi, id_bb_unique, isin, cusip, parsekyable_des (Bhupen's PARSEKYABLE_DES maps to `parsekyable_des`), each flagging every row of a repeated non-blank value; rule key `one_row_per_<key>`. When none of them is mapped, the old `one_row_per_key` offer stays exactly as it is (the old feeds keep their rules). |
| A6 | **present** is offered only when the element's column has no null in the latest profile (`null_rate == 0`); a column the profile does not know keeps the old offer. On every feed, not only a security master (owner's decision; deviation 5). **Identifier or code element**: a key in the identifier lists above, a key starting `id_` or ending `_id`, or `market_sector`; such an element gets no `not_negative`. |
| A7 | **The glossary upload's data type** keeps the found element's data type, as the prompt says, except where the file's column type does not fit it (`type_fits` false): then the file's type. Two rows: `id_bb_sec_num_src` and `id_common` become `string` (their values are text: "SEC EDGAR", and CUSIP-like numbers with leading zeros). Without this, Mapping proposes the wrong element for one and nothing for the other. Recorded as deviation 1. |
| A8 | **"Missing" alias**: the column name, lower case, is added when no phrase of the element (key, name, alias) has the same words. Bhupen's descriptions replace the definitions. The two repeated rows are written again with the same key (labelled `duplicate_in_file`). |
| A9 | **v2** (`make_v2.py`): Sheet1 only, the same header plus `ID_BB_GLOBAL_SHARE_CLASS_LEVEL`; MARKET_SECTOR the text "Equity"; QUOTE_CRNCY "USd" on rows 6, 14, ..., 190 (6 + 8k, 24 rows, none of rows 32, 75, 122, 156); PARSEKYABLE_DES of row 100 copied from row 99 and of row 180 from row 179. The share-class FIGI per row is `BBG` + 8 characters from a seeded generator + a check character (the FIGI check-digit algorithm), all distinct and not in the file. |
| A10 | **T4's labels**: the item card's "edited by", the Schedule section's "set by" and its history line, the exception fix's "added by" in the feed's Exceptions section and in the Exception manager. The other "added by", "set by" and "decided by" labels already use the people map. "approved by" on the Code view is not in the list and the old story asserts its id; it stays. |
| A11 | **The story's world**: `e2e/prepare.py` as today (glossary seed, demo products, demo teams); the contact "Pat Provider" is made in test 1, as the old story does. Riley is made a consumer of the product with `e2e.demo_consumer`, as in the old story. |
| A12 | **The mock for the story** (`ports/llm/mock_rules.py`): rule_builder learns "A, B and C are all V"; exception_fix waives a value pattern that is a currency in the wrong case (the USd group) and refers the other groups to the provider; query_builder learns a value filter by a column's value ("Information Technology companies", "on NASDAQ") and says it cannot map a phrase about a column the product lacks ("a market cap above 100 billion"); defect_drafter needs no change if its draft names the rule. Exact shapes follow the code. |
| A13 | **Playwright here**: `playwright.bbg.config.ts` sets `launchOptions.executablePath` from `REPLIT_PLAYWRIGHT_CHROMIUM_EXECUTABLE` when it is set (Replit's Nix Chromium); on the laptop it is unset and Playwright's own browser is used. `video: "on"` so each test records its own video (on the laptop only: deviation 6). The "Run baseline" workflow holds ports 8000/5173/5174, so it is stopped for the run and started again afterwards. |
| A14 | **The identifier-length group**: one exception group per fixed_length rule (figi, isin, cusip) and BR-08's group for row 75; the story checks them by their rule keys. |
| A15 | **T6**: the three tests already read only their own files; each gets a module-level list of the files it scans and a test that every one is under its own fixture folder and none under `fixtures/bbg`. |

## 3. Migration

None. The new profile facts are defaulted fields of the stored `columns` JSON; the issues are computed from them
(`issues_of`), as today.

## 4. Tasks

- **T1 Profile.** `core/domain/profiling.py` (`FileColumn.repeats`, `usual_length`, `length_outlier_rows`; two issue
  kinds), `core/steps/profiling.py`, `ports/llm/mock_rules.py` (`_issue_sentence`, `_profile_actions`),
  `apps/backend-ui/src/views/steps/ProfilePanel.tsx` and `api.ts` (the two labels). Tests: `tests/test_profiling_bbg.py`.
- **T2 Rule offers.** `core/steps/rule_candidates.py`, `core/steps/s09_rules.py` (null rate into the offers).
  Tests: `tests/test_rule_candidates.py` (offers), `tests/test_bbg_rules.py` (v1 through the real API on the mock).
- **T3 Generated fixtures.** `fixtures/bbg/make_glossary_upload.py` → `bbg_glossary_upload.csv`;
  `fixtures/bbg/make_v2.py` → `BBG_Security_master_v2.xlsx`. Tests: `tests/test_bbg_fixtures.py` (upload labels: 0
  invalid, 0 alias_conflict; v2's four changes; both scripts write the committed bytes again).
- **T4 Names.** `ItemCard.tsx`, `ScheduleSection.tsx`, `ExceptionsSection.tsx`, `ExceptionManagerView.tsx` and where they
  get the people map. Tests: `ItemCard.test.tsx` (the rule card), `ScheduleSection.test.tsx`.
- **T5 The story.** `e2e/tests/bbg_story.spec.ts`, `e2e/playwright.bbg.config.ts`, the mock (A12).
- **T6 Narrow.** `tests/test_source_catalogue.py`, `tests/test_glossary_seed.py`, `tests/test_demo_seed.py`.

Tests on Replit: the test files added or changed (pytest, vitest) and the new story. Not the full suite. One commit.

## 5. Results and deviations

Python 3.14 from `.runtime/python`, `PYTHONPATH=.runtime/baseline-packages:.`, `AZURE_OPENAI_*` unset (mock provider),
`pytest -p no:cacheprovider -n 6`. RED runs were made on a copy of `main` (`/tmp/base`) with the new tests copied in.

| Task | RED | GREEN |
|---|---|---|
| T1 Profile | `tests/test_profiling_bbg.py`: 6 failed | 21 passed (+136 related profiling and mock tests); `ProfilePanel` vitest 10 passed |
| T2 Rule offers | `tests/test_rule_candidates.py`: 12 failed, 11 passed; `tests/test_bbg_rules.py`: 1 failed | 23 passed; 1 passed (flagged rows 32, 75, 122, 156; trust 98.0, 200 rows, 4 flagged; no rule over 10 rows) |
| T3 Fixtures | `tests/test_bbg_fixtures.py`: 2 failed | 2 passed |
| T4 Names | vitest: 2 failed, 21 passed | 109 passed across 6 vitest files; `tsc --noEmit` clean |
| T5 Story (mock) | `tests/test_mock_bbg_story.py`: 3 failed, 2 passed; then the share-class element: 1 failed, 5 passed | 6 passed (with `tests/test_mock_rules.py`: 71 passed) |
| T5 Story (Playwright) | (new spec) | `npx playwright test -c playwright.bbg.config.ts`: 3 passed (1.7m) |
| T6 Narrow | none (see deviation 4) | 64 passed |

Final run of every test file added or changed (11 files): **175 passed**. The old demo story
(`npx playwright test -c playwright.demo.config.ts`): **1 passed** (2.6m).

**Migration head:** `0061`, unchanged. No migration added.

**The figures the story asserts** (`fixtures/bbg`, 200 rows):

| Load | Trust | Flagged | Outcome |
|---|---|---|---|
| v1, first load | 98.0 (threshold 90.0) | 4 of 200 (rows 32, 75, 122, 156) | released |
| v2, first Load now | — | — | failed_rolled_back (MARKET_SECTOR "Equity" does not cast to integer) |
| v2, Load now after code version 2 | 84.0 | 32 of 200 (24 USd, rows 99/100 and 179/180 of the copied PARSEKYABLE_DES, the 4 of v1) | held |
| v2 rerun after the waiver | 96.0 (it was 84.0); 24 rows waived | 8 of 200 | released |

Rule cards at Rules: `figi_fixed_length` 2 of 200, `isin_fixed_length` 1, `cusip_fixed_length` 1; BR-08 1 of 200 (row 75);
BR-12, BR-11, BR-14 and BR-13 none. Consumer: 200 rows in the whole table; "Information Technology companies on NASDAQ ...":
`Could not map: "a market cap above 100 billion"`, 27 of 200; the exchange chip edited to New York: 12 of 200 (CSV 13 lines).

**Files beyond the plan:**
- `tests/test_mock_bbg_story.py` (the mock's new shapes; a new file rather than `tests/test_mock_rules.py`).
- `core/domain/rules.py`: the `template` comment names `fixed_length` and `one_row_per` (comment only).
- `apps/backend-ui/src/views/FeedView.tsx`, `apps/backend-ui/src/views/steps/SchedulePanel.tsx`: pass the people map (T4).
- `tests/test_demo_data_scores.py`, `tests/test_demo_reference_rule.py`: one assertion each, with the owner's approval
  (deviation 5).

**Deviations:**
1. A7: the glossary upload keeps the found element's data type except where the file's type does not fit it
   (`id_bb_sec_num_src`, `id_common` become `string`).
2. T1: the code was written before the RED run; RED was measured on the `/tmp/base` copy.
3. Shell edits where the file tools were required: `sed -i` twice on a scratch test (deleted), and `cat >>` appending
   tests to `tests/test_rule_candidates.py`.
4. T6: no RED. The three tests already read only their own folders; the new tests pin that.
5. **`present` everywhere (owner's decision).** At first `present` followed the profile on a security master only; the
   owner chose "everywhere": a `present` rule on a column that is not complete in the profiled file is not offered on
   any feed. Two old assertions changed; no load changed outcome (every released load stayed released, every held one
   held), and the old demo story passes:
   - `tests/test_demo_data_scores.py::test_the_demo_files_score_what_the_script_says[syn_eod_prices]`: the first load's
     trust `"99.2"` → `"100.0"` (released either way); v2 stays `"88.6"` (held).
   - `tests/test_demo_reference_rule.py::test_the_isin_rule_between_the_demo_feeds_flags_the_unmatched_rows_and_scores_the_load`:
     the prices' first load `(held, 120, 1 + UNMATCHED = 41, "65.8")` → `(held, 120, UNMATCHED = 40, "66.7")`; the second
     load stays `(held, 123, 53, "56.9")`. Its comment was updated to match.
   - The rule that stopped being proposed, in both tests: `price_source_present` on `syn_eod_prices` (PRICE_SOURCE is
     blank on one row). It flagged 1 row of v1 and 1 row of v2; on v2 that row is flagged by another rule too, so v2's
     counts do not move. No other `present` rule changed on these feeds.
   - Also visible in these tests, unchanged by the scope decision (T2 as planned): `isin_fixed_length`,
     `cusip_fixed_length`, `issuer_lei_fixed_length` are now proposed, and `one_row_per_isin`/`one_row_per_cusip`
     replace `one_row_per_instrument_id` where isin or cusip is mapped (A5); none of them moves a score.
6. **Video (A13):** Replit's Nix Chromium has no Playwright ffmpeg (`npx playwright install ffmpeg` exited 2), so the
   config records video only when `REPLIT_PLAYWRIGHT_CHROMIUM_EXECUTABLE` is unset (the laptop). No video was recorded
   here. The config's test timeout is 900 s (the demo config's is 600 s).
7. **The MARKET_SECTOR type change reaches the code through the glossary.** Accepting the type change on the drift
   records the decision only; the code casts to the element's type. The story therefore has the owner upload
   `market_sector` as `string` (a glossary `update`, breaking for Riley's product: impact ticked) before the new go-live.
   The first Load now of v2 runs under code version 1 and fails its cast (`failed_rolled_back`, not held); after code
   version 2, Eden presses Load now again and that load is the held one (84.0).
8. A12, extended: the mock's glossary builder proposes `ID_BB_GLOBAL_SHARE_CLASS_LEVEL` as its own element
   `share_class_figi` (an alias of `figi` would be refused at Mapping: ID_BB_GLOBAL already maps to `figi`). The USd
   waiver reads the value pattern as `core/engine/pattern.py` writes it (`A | Aa | A`).
9. Not run: `ruff` (not installed here); no reviewer file exists.
