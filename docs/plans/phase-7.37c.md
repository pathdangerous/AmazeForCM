# Phase 7.37c — A second provider kept as its own copy; one gold copy built from a person's hierarchy

Branch `phase-7.37c` from `main` `71d6c36`. **No model call in mastering, matching or the gold copy**: deterministic code.
Migration `0057`. Owner ask (Bhupen): "You manage a copy of each and every source; you have only one security master, the
gold copy. Gold copy always has hierarchy: who wins over whom, on what field."

## 1. What exists (7.37a, 7.37b)

- `core/steps/mastering.py` masters a released load of the Bloomberg source after the release, in its own transaction:
  matching (provider id, FIGI, ISIN + MIC, SEDOL1, CUSIP + COUNTRY; valid values only), conflicts for a person, then
  `write_records()` into Bloomberg's tables (`security_xref`, `security_master`, `security_equity`, `security_issuer`).
- `securities` is the register of internal IDs (`AMZ` + six digits): `provider` and `provider_id` CHECKed to `bloomberg`.
- `feed_master_sources` allows `security_master` + `bloomberg` only (`ck_feed_master_sources_kind_and_provider`).
- The seed glossary has 89 elements; the mock maps a column when exactly one type-fitting candidate scores 1.0.
- `fixtures/masters/SYN_RFT_Security_Master_v1.csv`, its manifest and `make_rft_security_master.py` (uncommitted, the
  owner's): 100 rows built from Bloomberg v1 with seed 20261207: 88 matched, 1 invalid ISIN found by SEDOL, 1 conflict
  (ISIN + MIC of BBG row 65, SEDOL of BBG row 16), 10 Refinitiv-only, 10 Bloomberg-only; field differences listed in its
  docstring. Measured: the script, run on `make_demo_data.py`'s v1, writes the committed CSV byte for byte (CRLF line ends:
  the `csv` module's).

## 2. Assumptions (none changes the scope)

**T1 — the file and the glossary**

1. The 19 columns that name a concept Bloomberg's file already uses read that element (7.37b rule). Each pair, and how the
   mock reaches it (all are the same concept; the generator derives each from that Bloomberg field):

   | Refinitiv column | Element (Bloomberg field) | How |
   |---|---|---|
   | ISIN | `isin` (ID_ISIN) | key |
   | CUSIP | `cusip` (ID_CUSIP) | key |
   | SEDOL | `sedol` (ID_SEDOL1) | key |
   | MIC | `exchange_mic` (ID_MIC_PRIM_EXCH) | existing alias `mic` |
   | TICKER | `ticker` (TICKER) | key |
   | LEI | `issuer_lei` (ID_LEI) | existing alias `lei` |
   | CURRENCY | `currency` (CRNCY) | key |
   | COUNTRY_OF_INC | `cntry_of_incorporation` (CNTRY_OF_INCORPORATION) | new alias `country_of_inc` |
   | INSTRUMENT_TYPE | `instrument_type` (SECURITY_TYP) | key |
   | ASSET_CATEGORY | `asset_class` (MARKET_SECTOR_DES) | existing alias `asset_category` |
   | GICS_SECTOR | `gics_sector_name` (GICS_SECTOR_NAME) | new alias `gics_sector` |
   | SHARES_OUTSTANDING | `eqy_sh_out` (EQY_SH_OUT) | new alias `shares_outstanding` |
   | FREE_FLOAT_PCT | `eqy_free_float_pct` (EQY_FREE_FLOAT_PCT) | new alias `free_float_pct` |
   | MARKET_CAP | `market_cap` (MARKET_CAP) | key |
   | DIVIDEND_YIELD | `eqy_dvd_yld_ind` (EQY_DVD_YLD_IND, indicated yield: the generator's source) | new alias `dividend_yield` |
   | BETA | `eqy_beta` (EQY_BETA) | new alias `beta` |
   | COMMON_NAME | `name` (NAME, the short security name) | new alias `common_name` |
   | ORG_NAME | `long_comp_name` (LONG_COMP_NAME, the full company name) | new alias `org_name` |
   | EXCHANGE_COUNTRY | `country` (COUNTRY: in both files the listing market's country) | new alias `exchange_country` |

2. **AS_OF_DATE reads `price_date`**: an element fits, through its existing alias `as_of_date` (the business date the values
   apply to). No new element, no element changed. If the owner wants a separate `as_of_date` element, the alias must move
   from `price_date` (an owner's decision, like 7.37a A1).
3. Five new elements, for the Refinitiv-only fields: `ric`, `perm_id`, `issuer_perm_id`, `trbc_economic_sector`,
   `trbc_industry`: key = the column in lower case, name = the column, a definition of my own, domain `security_master`,
   no aliases, type from the file (`perm_id` and `issuer_perm_id` `integer`, the rest `string`). The seed has **94**
   elements. The nine new aliases sit on Bloomberg elements (they had none): the seed test now allows exactly these.
4. `scripts/make_demo_data.py` gains `make_rft()`: after the Bloomberg files, it reads back `SYN_BBG_Security_Master_v1.csv`
   from the output folder and builds `SYN_RFT_Security_Master_v1.csv` and its manifest with a `random.Random(20261207)` of
   its own (the owner's script, folded in unchanged in what it computes). `tests/test_demo_rft_file.py` checks the CSV is
   byte-identical to the committed one and the manifest equal to the committed one (counts included).
5. **`.gitattributes` gains `fixtures/masters/SYN_RFT_Security_Master_v1.csv -text`** (a file the brief does not name): the
   repository's `* text=auto eol=lf` would store and check out the reference with LF, while the generator writes CRLF, so the
   byte test would fail on every fresh checkout (Replit included).
6. `make_rft_security_master.py` is not committed and not deleted (left for the owner).

**T2 — the second master source, its own copy**

7. Providers are `bloomberg` and `refinitiv` (`core/steps/master_sections.py: PROVIDERS`). 0057 re-creates two CHECKs with the
   wider list: `ck_feed_master_sources_kind_and_provider` and `ck_securities_provider`. No guard is loosened otherwise;
   `ck_security_xref_provider` stays `bloomberg` (Bloomberg's copy).
8. `securities` stays the one register of internal IDs: a Refinitiv record that no step recognises gets the next ID with a
   `securities` row (provider `refinitiv`, provider id = PERM_ID). That is identity, not a merged value.
9. **Refinitiv's copy** is `security_source_values`: one row per (security, provider, element) version, `version` = previous
   + 1 (guard), `value` jsonb as delivered, `invalid_reason` from the 7.37b checks for an element that is a checked
   identifier (`isin`, `cusip`, `sedol`, `issuer_lei`, `figi`), the load and its feed. A row only when the value differs from
   the current one; a first delivery that is blank writes nothing; a value that becomes blank writes a JSON null version (so
   the gold copy falls through). Provider CHECK: `refinitiv` only (Bloomberg's copy is the 7.37a tables, unchanged).
10. **Matching** is 7.37b's, with step 1 the provider's own id: PERM_ID (`perm_id`) for Refinitiv, from `securities` of
    provider `refinitiv` and Refinitiv's current `perm_id` values. A Refinitiv record has no FIGI, so step 2 is skipped. The
    index of known identifiers adds Refinitiv's current `isin`, `exchange_mic`, `sedol`, `cusip` and `country` to
    Bloomberg's, for loads of either provider (a later Bloomberg load recognises a Refinitiv-only security). Nothing
    changes for Bloomberg-only data. `Mastered` gains `matched_by` (records per first step that found them, `new` for new
    IDs) and `gold` (gold rows written); `mastering_runs` is unchanged (`versions` = Refinitiv rows written).
11. Refinitiv writes **no** `security_events` (presence stays Bloomberg's; a Refinitiv run's `gone` is 0).
12. **Conflicts**: `match_conflicts` unchanged; a conflict's provider is the provider of its feed's latest master-source
    version that names one. Deciding a Refinitiv conflict writes the record to Refinitiv's copy (Same as: into that
    security; New security: a `securities` row of provider `refinitiv`), then recomputes that security's gold copy.
    `ConflictShown` gains `provider`.
13. **Deleting a feed**: `amaze_delete_feed()` (new version) refuses (`2BP01`) while another feed's master rows name a security
    this feed first made (that FK would otherwise fail); the step names those feeds first (`has_dependents`, 409, 7.32a's
    outcome). It deletes the feed's `security_source_values` and `security_gold` rows; the step then recomputes the gold
    copy of the other feeds' securities those gold rows were on.

**T3 — the hierarchy**

14. `gold_hierarchies` (append-only, one global sequence of versions, not per feed): `version` (unique; previous + 1 under
    the advisory lock `amaze_gold_hierarchy`, taken by the guard), `default_order` text[] (at least one provider),
    `overrides` jsonb (element key -> provider list, at least one), `decided_by`. Guard: every provider known, none twice in
    one list, every override key a glossary element key. **0057 writes version 1**: default `bloomberg`, `refinitiv`;
    `eqy_sh_out` and `eqy_free_float_pct`: `refinitiv`, `bloomberg` (Bhupen's example), `decided_by` `seed`.
15. Typed refusals, named by the step before the database: `unknown_element`, `unknown_provider`, `duplicate_provider` (422);
    the same rules as the current version: `gold_rules_unchanged` (nothing written); saved: `gold_rules_saved` (with the
    gold rows written). Shown: `gold_rules_shown` (current, every version, the providers).
16. `GET /api/amaze/masters/gold-rules` (every backend role), `POST /api/amaze/masters/gold-rules` (`backend_team`).
17. Locks: `amaze_security_master` (the step), then `amaze_gold_hierarchy` (the guard); then the gold copy of every security
    is recomputed in the same transaction. CLAUDE.md's lock order gains `amaze_gold_hierarchy` last.

**T4 — the gold copy**

18. A provider's values for a security, by element: Bloomberg's = the section map's elements (A from the current xref row,
    B to J from the version in force; a mnemonic in two tables is read from its first section); Refinitiv's = its current
    source values. Each carries the load its row was written by.
19. Winner of an element: its override order if any, else the default order; the first provider in it whose value is not
    blank (None or empty text) and not marked invalid. A provider not in the order never wins. No provider with a value: the
    gold keeps its last value (nothing written; 7.37a A10's rule for the xref).
20. `security_gold` (append-only): internal ID, element key, value (jsonb, not null), provider, hierarchy version (FK), the load
    and feed the value came from. A row only when the gold value or its winner changes (a new hierarchy version alone writes
    nothing). Guard: a released load of the row's feed (0055's `amaze_guard_master_load()`), provider known (CHECK).
    **Decided while building T4** (the brief's two statements only agree this way): when the new winner offers the *same*
    value as the row in force and that row's provider is still in the order and still holds the value, nothing is written
    ("the winner changes" only counts when the value changes or the old winner can no longer stand). Otherwise putting
    Bloomberg first for `eqy_sh_out` would write 89 rows (every matched security), not the brief's 30. Values are compared
    as numbers when both read as numbers (the engine keeps decimals as exact strings), else exactly.
21. Recomputed (`core/steps/gold_copy.py: recompute_gold()`): inside each mastering run of either provider, for the
    securities mastered; after a conflict decision, for its security; after a new hierarchy version, for every security;
    after a feed delete, as in 13. Securities mastered before 0057 get their gold copy at the next of these.
22. "Disagree": two providers both hold a non-blank value and the values differ (numbers compared as numbers, text exactly).

**T5 — the Masters page**

23. `SecurityShown` gains `providers` and `gold`: sections A, B, C, D, E, J (titles from the section map; an element in
    two sections shows in the first), then **Other provider fields**; each field: element, label (the Bloomberg mnemonic,
    else the element's glossary name), gold value, winner, each provider's value, `disagree`, the gold history (value,
    winner, hierarchy version, load, when).
24. The list gains `providers` (`B`, `R`, `B+R`) and `disagree`; `?disagree=true` keeps only securities with one
    disagreement or more. Name, ticker, ISIN, type and country come from the gold copy, else from Bloomberg's fields.
25. **Masters -> Gold copy rules** is the nav item `gold-rules` (`#/gold-rules`), in the Masters group for the full menu and
    both personas: the current default order and overrides (editable by the backend team), and every version.

**T6 — demo**

26. Part 10 of the local `Claude outputs/Amaze-demo-script-v3.md`; the local zip rebuilt (with the Refinitiv file and its
    manifest). `tests/test_demo_rft.py` runs Part 10 through the real API on the mock and pins the Refinitiv load's trust
    score, the mastering counts and the gold counts.

## 3. Migration 0057

`ck_feed_master_sources_kind_and_provider` and `ck_securities_provider` re-created (`bloomberg` or `refinitiv`);
`security_source_values`; `gold_hierarchies` (+ version 1); `security_gold`; guards as in 9, 14, 20; append-only triggers;
`amaze_delete_feed()` new version (13). Downgrade stops while a Refinitiv source, a Refinitiv security, a source value, a
gold row or a hierarchy version after 1 exists.

## 4. Tasks (each test first, RED then GREEN)

- **T1** glossary (5 elements, 9 aliases), `make_rft()`, `.gitattributes`. Tests: `tests/test_demo_rft_file.py`,
  `tests/test_glossary_seed.py` (94), the counts in `tests/test_demo_seed.py` and `tests/test_api_amaze.py`; unchanged and
  passing: `test_demo_data_scores.py`, `test_demo_reference_rule.py`, `test_demo_bbg_scores.py`, `test_demo_bbg_v3.py`,
  `test_evaluation.py`, the D8 tests.
- **T2** 0057 (sources, register, copy, delete), `core/steps/mastering.py`, `match_conflicts.py`, `feed_lifecycle.py`.
  Tests: `tests/test_rft_mastering.py` (from the manifest).
- **T3** `core/steps/gold_rules.py`, routes. Tests: `tests/test_gold_rules.py`.
- **T4** `core/steps/gold_copy.py`, hooks. Tests: `tests/test_gold_copy.py`.
- **T5** `masters_page.py`, `MastersView.tsx`, `GoldRulesView.tsx`, navigation. Tests: pytest and vitest.
- **T6** demo script Part 10, zip, `tests/test_demo_rft.py`.

## 5. Measured

- T1: with the 5 elements and 9 aliases, `test_demo_data_scores.py`, `test_demo_reference_rule.py`,
  `test_demo_bbg_scores.py`, `test_demo_bbg_v3.py`, `test_evaluation.py` (25 of 31) and the D8 tests pass unchanged; no D8
  outcome moved. The mock maps all 25 Refinitiv columns (`tests/test_demo_rft_file.py`).
- T2, on Bloomberg v1 then the Refinitiv file (`tests/test_rft_mastering.py`): 99 mastered (88 by ISIN and MIC, 1 by SEDOL1,
  10 new), 1 conflict, 2461 values, the Bloomberg tables unchanged.
- T6, in the demo's order (all of Part 9 first; `tests/test_demo_rft.py`): trust 100.0 (100 rows, none flagged), released;
  98 mastered, 10 new IDs, 2436 values, **two** conflicts, 827 Refinitiv gold rows; Bloomberg first for `eqy_sh_out` writes
  30. **Found:** the second conflict comes from Part 9: deciding that the v3 record (ISIN of AMZ000021, SEDOL1 of AMZ000022)
  is "Same as AMZ000021" put AMZ000022's SEDOL1 into AMZ000021's cross-reference, so Refinitiv's record of AMZ000022 names
  both by SEDOL1. That is 7.37b's rule working as written; Part 10 tells the person to decide both.
- **Found by the full run, caused by T1's aliases (decided here, reported):** the 7.19 sample glossary file's "new" row was
  `dividend_yield` ("Annual dividend per share divided by the close price"), the same concept the glossary now reads through
  the alias `dividend_yield` on `eqy_dvd_yld_ind`, so it became an `alias_conflict`. The alias is right; the sample's new
  row became `payout_ratio` (a concept the glossary does not hold), and the places naming it follow:
  `fixtures/glossary/sample_upload.csv`, `docs/demo.md`, `e2e/tests/demo_story.spec.ts`. `tests/test_glossary_upload.py`'s
  made-up key `beta` (now an alias of `eqy_beta`) became `bravo`.
- **Found by the full run, not caused by 7.37c, not fixed:** `tests/test_demo_reference_rule.py` fails on this branch and
  on `main` 71d6c36 alike when the laptop's local date (2026-12-08) is ahead of UTC (2026-12-07 19:00): no prices load is
  made (`scored == []`). It passed on this branch earlier the same day. Likely the 7.32a business-date check comparing a
  local date with a UTC one; root cause not confirmed. **That guess was wrong:** see `phase-7.37d.md` (the test read the wall
  clock; 7.32a's business date moves to the next day at 18:30 UTC).
- Changed existing tests, each for a reason in this plan: `test_glossary_seed.py`, `test_demo_seed.py`, `test_api_amaze.py`
  (94 elements), `test_master_source.py` (refinitiv is now a known provider: the "unknown provider" case uses `factset`),
  `test_feed_delete.py` (two new feed tables), `test_migrations.py` (head 0057, a reviewed nullable check, the 0057 test; the
  0056 test writes its invalid mark with SQL, because today's `master_load()` reads 0057's tables, absent at 0056), the UI
  menus (`App.persona.test.tsx`, `phase711.shell.test.tsx`).
