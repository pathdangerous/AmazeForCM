# Phase 7.37a — The security master from one Bloomberg feed (equity)

Branch `phase-7.37a` from `main` `ab18257`. **No model call in mastering**: deterministic code, like step 13. Migration
`0055`. Owner ask (Bhupen): "If you implement security master, you have implemented the heart."

## 1. What exists today (read from the code)

- **The source skeleton** `fixtures/masters/Bloomberg_SM_Feed.csv` (Bhupen's; columns `section, section_title, order,
  mnemonic, description`; no data). In-scope rows: A 16, B 14, C 12, D 11, E 14, J 10 = 77. Eight mnemonics appear in two
  in-scope sections (`ID_BB_COMPANY` A+B, `ID_MIC_PRIM_EXCH` A+C, `EQY_PRIM_SECURITY_COMP_EXCH` C+E,
  `ID_BB_ULTIMATE_PARENT_CO` A+J, `ID_LEI` A+J, `INDUSTRY_SECTOR`, `INDUSTRY_GROUP`, `INDUSTRY_SUBGROUP` D+J): **69 unique
  columns**, as the brief expects. `PAR_AMT`, `EQY_SPLIT_DT`, `EQY_SPLIT_RATIO` are also in F or I (out of scope): kept by E.
- **A scheduled load finishes** in one place: `DailyFetch._run_received()` (`apps/api/jobs.py`) runs step 12, the engine, then
  `finish_scheduled_load()` (steps 13, 15, 20) in one transaction and commits. The daily job, Load now and the 7.14 rerun all
  pass through it. A go-live test load does not (and is never `released`).
- **A scheduled load names its go-live** (`loads.go_live_id`, required for `scheduled`), and the go-live pins the mapping ids
  it approved. So the column -> element map a load ran under is exactly known.
- **Standard records** hold one JSON object per file row keyed by **element key** (`standard_records.values`), with the rule
  keys that flagged the row. Two columns can never share an element: the curated SELECT names its columns by element key.
- **The mock maps a column** only when exactly one type-fitting candidate scores 1.0 (its words equal an element's key, name
  or alias); two such candidates are a tie for the steward (`ports/llm/mock_rules.py: mapping()`).
- **The seed glossary** has 33 elements (`fixtures/glossary/enterprise_glossary.json`); `tests/test_glossary_seed.py`
  pins the count, 2-3 aliases each, no key or alias twice, and "no real data" (no vendor names, no UPPER_SNAKE codes).
  Rule 6 is void; CLAUDE.md says to change these checks in the phase that brings in real data: this one does (Bloomberg's
  mnemonics and descriptions).
- **`scripts/reset_demo.py` does not pin a count**: it prints the count it seeded; `tests/test_reset_demo.py` compares it with
  `len(load_seed_elements())`. The only stated count is in the local demo script; that line is updated.
- **A per-feed person's setting** has a model: 7.35's `feed_file_patterns` (versioned, append-only, `backend_team`, a panel in
  the feed page's Schedule section and in the onboarding's Schedule & SLA step, `SchedulePanel.tsx`).
- **The backend menu** has an empty "Masters" group (`apps/backend-ui/src/navigation.ts`).
- The latest `amaze_delete_feed()` is 0053's.

## 2. Assumptions

**Blocking (changes T1's scope; asked before any code):**

A1. **Decided (owner, 2026-12-07): move the alias** (§6 option 1), on two conditions: the four pinned scores and the 7.32c
figures come out unchanged with their tests unchanged (otherwise stop, restore nothing); every place naming the bond's
issuer element is updated and listed (§7). The question was: **the mnemonic `ISSUER` cannot get the key `issuer` without changing the bond demo feed.** `issuer` is already an alias
of the seed element `issuer_name`, so (a) the glossary would hold `issuer` twice (refused by the seed test and by 7.19's
alias rule), and (b) the bond feed's own `ISSUER` column would then have two exact candidates (a tie for the steward) instead
of mapping to `issuer_name`, which moves its onboarding and may move its pinned scores. Without a new element, the mock maps
both Bloomberg `ISSUER` (alias) and `ISSUER_NAME` (key) to `issuer_name`, and one element cannot hold two columns. See §6.

**Not blocking (decided here):**

A2. `TICKER`, `COUNTRY_OF_RISK` and `ISSUER_NAME` already are seed keys (`ticker`, `country_of_risk`, `issuer_name`): the
existing element serves the mnemonic (key = mnemonic in lower case still holds); no second element. **Decided (owner,
2026-12-07, found in T1):** `ID_ISIN` is read by `isin` and `ID_CUSIP` by `cusip` (their aliases `isin_id`, `cusip_id` have
the same words, score 1.0, and a new element would tie). The section map records every column's element
(`bbg_sections.json`, `elements`), so section A still names them by their Bloomberg mnemonics. **64 new elements, 97 in
all.** Other mnemonics whose meaning equals a seed element are listed in §9, not changed.
A3. New elements: key = mnemonic in lower case, name = the mnemonic, definition = the skeleton's description (for a
mnemonic in two sections, the first in-scope section's), domain `security_master`, no aliases (an alias could tie another
feed's column), a type chosen so the generated file's profiled type fits (identifiers of letters and digits `string`;
digits-only identifiers `integer`; amounts, ratios, percentages, beta, par `decimal`; split date `date`). The seed test keeps
its checks for the original 33 and checks the new ones against the section map.
A4. The section map `fixtures/masters/bbg_sections.json` is built by code (`scripts/make_bbg_sections.py`) from the skeleton:
sections A, B, C, D, E, J with their titles and mnemonics in the skeleton's order, the table each section goes to, and the
69 unique columns in first-seen order. A test rebuilds it in memory and compares.
A5. The demo file is a **CSV** (Bloomberg's per-security delivery is delimited; Bhupen's file is named `BBG security master
<date>`): `SYN_BBG_Security_Master_v1.csv`, `SYN_BBG_Security_Master_v2.csv`, written by `scripts/make_demo_data.py` with
its **own** `random.Random` seed, after the prices and bonds, so those files keep every cell value (their xlsx bytes carry
a timestamp, so values are what `tests/test_demo_bbg_file.py` pins, measured before the change). 100 equities in v1. v2: 5
securities change their market cap, one its `NAME`, one its sectors (`INDUSTRY_SECTOR` and `GICS_SECTOR_NAME`); 3 new
securities; 2 gone. Identifiers: ISIN (Luhn on the letters-to-digits), CUSIP (the 9th digit), SEDOL (weights 1,3,1,7,3,9),
all passing; `ID_BB_GLOBAL` is FIGI-shaped (`BBG` + 8 consonant-or-digit characters + a check digit, Luhn as FIGI uses).
Every field of every row is filled and no number is negative (beta included): each string or date element gets the
"is present" rule and each number "is not negative" (`core/steps/rule_candidates.py`), so an empty split date on most rows
would hold the load and nothing would be mastered.
A6. **Which values are a security's**: mastering reads the load's `standard_records` by the element key the section map
names for each mnemonic (owner: "mastering reads by element"). A field whose element is not in the record (the column was
not mapped, or mapped elsewhere by a person) is absent, not an error.
A7. Every row of a released load is mastered, flagged rows included: the load was certified as a whole.
A8. A row with no `ID_BB_GLOBAL` is not mastered and is counted in the run (`skipped_rows`); not a failure. The same
`ID_BB_GLOBAL` twice in one load is `mastering_failed` ("ID_BB_GLOBAL <value> appears more than once"): nothing written
for that load except the failed run.
A9. **Versions are per table**: a security gets a new `security_master` version only when one of its B-D values changed,
a new `security_equity` version only for E, a new `security_issuer` version only for J. Values are compared as stored JSON.
A10. **Cross-reference**: one row per (security, identifier type) when the value is new or differs from that pair's
current value; the latest is current. A value that becomes empty writes nothing (the last value stays current; removal of
an identifier is 7.37b's question).
A11. **Gone and back**: a security in the feed's last mastered load but not in this one gets a `security_events` row
`not_in_latest_load`; one that comes back gets `in_latest_load`. "In latest load" on the list is computed from the last
mastered load of its feed. Never deleted.
A12. The internal ID is issued by the PostgreSQL sequence `security_internal_id_seq`: `'AMZ' || lpad(nextval, 6, '0')`.
Gaps (a rolled-back mastering) are allowed; an ID is never reused.
A13. **When**: `_run_received()`, after its commit, when the load's status is `released` and its feed is the current
security master source: `master_load()` in a new transaction. A failure is caught there: its own transaction writes the
`mastering_failed` run and tells the backend team ("Mastering failed: <feed code>"); the load stays released. Same for the
rerun (a rerun that releases a held load masters it). A held, failed or quarantined load is not mastered.
A14. **Locks**: the feed row (`FeedRepository.lock()`), then the advisory lock `amaze_security_master` (new, last in the
order; securities are shared across feeds of one provider). The "already mastered" check is read after both are held.
A15. **Refusals**: mastering a load twice is `already_mastered` (unique `load_id` on `mastering_runs`; the step checks
first); a load not released is `not_released`; a feed that is not a master source is `not_a_master_source`. Typed results
in `core/steps/mastering.py`: `mastered`, `mastering_failed`, `already_mastered`, `not_released`, `not_a_master_source`.
A16. **The setting** (T2): `feed_master_sources` (append-only, `version` = previous + 1, `kind` and `provider` both set or
both NULL = "not a master source", `decided_by`). Kinds: `security_master`; providers: `bloomberg` (CHECKs). The guard
refuses a second feed whose current version is the same kind and provider (under the advisory lock
`amaze_master_sources`); the step names it first: `master_source_exists` (409, names the feed). Also typed:
`master_source_shown`, `master_source_saved`, `master_source_unchanged`. Every backend role reads; `backend_team` sets.
Lock: feed row, then the advisory lock. The Schedule & SLA step's "not set" list does not include it (optional).
A17. The setting may change after loads were mastered; securities stay (they carry provider and feed). Unsetting a source
stops mastering of later loads only.
A18. **Storage**: section values in `jsonb` keyed by mnemonic (`fields`); the guard checks the keys are the table's
sections' mnemonics. One row per version, `(internal_id, version)` unique, each row names its `load_id` and `feed_id`.
A19. **Masters page**: list (internal ID, `NAME`, `TICKER`, `ID_ISIN`, `SECURITY_TYP`, `COUNTRY`, in latest load) with a
search over internal ID, name, ticker and every current cross-reference value (case-insensitive substring); detail: A as
the cross-reference list (type, value, load), then B, C, D, E, J in the skeleton's order, each field with its current value,
the load of its version, and its history (each version where the value changed: version, load, value). Read-only; every
backend role; `GET /api/amaze/masters/securities?q=`, `GET /api/amaze/masters/securities/{internal_id}` (typed
`securities_listed`, `security_shown`, `security_not_found`).
A20. Trust scores of the new feed are whatever the mock's rules give on the demo files, measured once and pinned in
`tests/test_demo_bbg_scores.py` (the brief asks to measure, not to target).

## 3. Storage (migration 0055)

- `feed_master_sources` (append-only): `id`, `created_at`, `feed_id` (FK), `version` (unique per feed), `kind`, `provider`,
  `decided_by`. Guard `amaze_guard_feed_master_source()`: version = previous + 1; one current per kind and provider.
- `securities` (append-only): `internal_id` (PK, from the sequence), `provider`, `provider_id` (unique per provider),
  `feed_id`, `first_load_id`, `created_at`.
- `security_xref` (append-only): `internal_id`, `id_type` (an A mnemonic), `value`, `provider`, `load_id`, `feed_id`.
- `security_master`, `security_equity`, `security_issuer` (append-only): `internal_id`, `version`, `fields` jsonb,
  `load_id`, `feed_id`. Guard: version = previous + 1 per security; the keys of `fields` are the table's mnemonics.
- `security_events` (append-only): `internal_id`, `event` (`not_in_latest_load`, `in_latest_load`), `load_id`.
- `mastering_runs` (append-only): `load_id` (unique), `feed_id`, `outcome` (`mastered`, `mastering_failed`), counts
  (`securities`, `new_securities`, `versions`, `gone`, `skipped_rows`), `error` (only on failure). Guard: `mastered` needs a
  released load of a feed whose current master source is set.
- Every write guard checks the load is `released` and of the row's feed. Every table has `feed_id`; `amaze_delete_feed()`
  (new version) deletes them, securities last. The downgrade refuses while any of these tables has a row.

## 4. Tasks (test first: RED then GREEN, each pasted in the report)

- **T1** `scripts/make_bbg_sections.py` + `fixtures/masters/bbg_sections.json`; `scripts/make_demo_data.py` writes the two
  CSVs; the seed glossary's new elements. Tests: `tests/test_bbg_sections.py` (the map matches the skeleton, 69 columns),
  `tests/test_demo_bbg_file.py` (the files have exactly the map's columns, check digits pass, v2's changes, prices and bonds
  byte-identical to before), `tests/test_glossary_seed.py` (33 + new), `tests/test_demo_data_scores.py` unchanged.
- **T2** migration 0055 (the setting's part), `core/steps/master_source.py`, routes, `MasterSourcePanel.tsx` in the feed
  page's Schedule section and the Schedule & SLA step. Tests: the version guard, `master_source_exists`, rights, the panel.
- **T3** the rest of 0055, `core/steps/mastering.py`, the hook in `apps/api/jobs.py`. Tests: v1, v2, held, failure, twice,
  delete, downgrade.
- **T4** `core/steps/masters_page.py`, `apps/api/routers/masters.py`, `MastersView.tsx` (list and detail), the menu item.
  Tests: pytest for both answers; vitest for both views.
- **T5** Part 9 of `Claude outputs/Amaze-demo-script-v3.md`; `Claude outputs/amaze-demo-data.zip` rebuilt;
  `tests/test_demo_bbg_scores.py`.

## 5. Files (planned; the files changed in fact are listed in §10 and in the commit)

`fixtures/masters/Bloomberg_SM_Feed.csv` (committed as given), `fixtures/masters/bbg_sections.json`,
`scripts/make_bbg_sections.py`, `scripts/make_demo_data.py`, `fixtures/glossary/enterprise_glossary.json`,
`migrations/versions/0055_security_master.py`, `core/repositories/tables.py`, `core/repositories/masters.py`,
`core/steps/master_source.py`, `core/steps/mastering.py`, `core/steps/masters_page.py`, `apps/api/jobs.py`,
`apps/api/routers/masters.py`, `apps/api/main.py`, backend-ui (`navigation.ts`, `App.tsx`, `api.ts`,
`views/MasterSourcePanel.tsx`, `views/MastersView.tsx`, `views/steps/SchedulePanel.tsx`, `views/ScheduleSection.tsx`, tests),
the tests named above, `CLAUDE.md`, `BUILD_PLAN.md`, `docs/ui-polish.md`, this plan.

## 6. The open question (A1)

Options, each keeping prices untouched:

1. **Move the alias** (recommended): the seed element `issuer_name` drops its alias `issuer` and the new element `issuer`
   (key = mnemonic) is added. The bond file is unchanged, but its `ISSUER` column then maps to `issuer`, not
   `issuer_name` (the "issuer is present" rule follows the element); its pinned scores must stay 98.8 / 86.6 or this stops.
   The bond part of the demo script names `issuer` instead of `issuer_name`.
2. **A different key for one mnemonic**: the new element is `bbg_issuer` (name "Issuer (Bloomberg short)"), and the mock
   learns one rule: when two columns of one feed would take one element, the column matching it by key keeps it and the
   other takes its best remaining candidate. Bonds unchanged; one key is not the mnemonic; the mock changes.
3. **Leave `ISSUER` out of 7.37a**: no element for it; the person excludes the column at Mapping (demo step), section B shows
   it empty. Bonds and the mock unchanged; 68 columns loaded.

**Chosen: 1.**

## 7. Every place naming the bond's issuer element (condition 2)

With the alias moved, the bond file's `ISSUER` column maps to `issuer`, and its rule `issuer_name_present` ("Issuer name is
present.") becomes **`issuer_present`** ("Issuer is present."): the generic `present` template follows the element key.

| Place | Today | After |
|---|---|---|
| `fixtures/glossary/enterprise_glossary.json` | `issuer_name` aliases `issuer`, `issuer_legal_name` | `issuer_legal_name` only; new element `issuer` |
| `scripts/make_demo_data.py` line 246, a comment | "4 rows: issuer name is present" | "4 rows: issuer is present" (comment only: the files stay byte-identical) |
| `Claude outputs/Amaze-demo-script-v3.md` line 179 (local) | "Keep it, **issuer name is present** and ..." | "Keep it, **issuer is present** and ..." |
| `tests/test_glossary_seed.py` | 2-3 aliases for every element | `issuer_name` keeps 1 alias (the test names it as the one exception) |
| `fixtures/gold/mappings.json` case 27 (`issuer` -> `issuer_name`, "alias only") | frozen | **not changed** (frozen; see §8) |
| `tests/test_evaluation.py` (the mock's pinned gold score) | 25 of 31 | **moves; see §8** |

Searched and **not** naming the bond's element (unchanged): the e2e stories (`poc_story`, `operator_story`, `demo_story`,
`operator_flow.ts`, `screens/`), `docs/demo.md`, `tests/test_demo_data_scores.py`, `tests/test_demo_reference_rule.py`.
Naming `issuer_name` but not the bond feed (unchanged): `fixtures/demo/products.json` and `tests/test_demo_seed.py` (the
seeded demo product `demo_bond_reference` keeps `issuer_name`, which still exists); the consumer UI's stub fixtures (`issuer`
is a stub product column); `docs/plans/phase-1.md`, `phase-2.md`, `phase-5.md` (history).

## 8. Measured before any code (in memory; no repository file changed)

- **Condition 1 holds.** A scratch pytest plugin seeded the planned glossary (alias moved, the new elements) and ran
  `tests/test_demo_data_scores.py` and `tests/test_demo_reference_rule.py` unchanged: `7 passed` (prices 99.2 / 88.6, bonds
  98.8 / 86.6, the reference rule 40 of 120 at 65.8 and 56.9).
- **Another pinned figure moves: the mock's score on the frozen gold set** (`tests/test_evaluation.py`, "the baseline phase 8
  compares Azure OpenAI with"). The evaluator reads the live seed glossary (`agents/evaluate_mappings.py: seed_glossary()`).
  Today 25 of 31, mean tie 5.0. With the planned glossary: **24 of 31**, mean tie 4.25, recall unchanged (27):
  - case 27 `issuer`: was `issuer_name` (right), now `issuer` (a wrong map). Cause: the alias move. With only the original
    33 keys (alias moved) it is still a miss: 24 of 31.
  - case 15 `quote_ccy`: was `currency` (already a wrong map), now a tie `quote_crncy`, `currency` (still a miss). Cause:
    the new elements alone, whatever ISSUER does.
  Stopped here: a decision for the owner (re-pin the baseline, or evaluate against a frozen copy of today's glossary).
- **Decided (owner, 2026-12-07): freeze the evaluation glossary.** Today's 33-element seed glossary is copied as it is to
  `fixtures/gold/glossary_v1.json`, beside the frozen gold set, and the evaluator reads that copy as the gold set's own
  glossary (`agents/evaluate_mappings.py`). `tests/test_evaluation.py` stays unchanged at 25 of 31. Why: a gold set is only
  valid against the glossary it was written for (case 27 is "alias only" because `issuer` was an alias); the live glossary
  now has the Bloomberg elements. `tests/test_gold_set.py` pins the copy's hash beside the gold file's.
- **Follow-up (not in 7.37a):** a gold set v2 written against the grown glossary, to measure mapping on it.
- **Found in T1, not fixed (pre-existing):** `lei()` in `scripts/make_demo_data.py` computes the ISO 17442 check digits on
  the 18 characters without appending "00", so the bond files' LEIs fail mod 97. Fixing it would change the bond files'
  values, which the owner ruled out; the Bloomberg file uses a correct `lei_iso()`.

## 10. Found by the full run: what the grown glossary changed elsewhere

The first `pytest -q -n 6` gave `7 failed, 5251 passed, 5 skipped, 4 errors`. Each cause, and what was done:

- **The D8 file** (`fixtures/synthetic/Synthetic_Security_Master.xlsx`, unchanged; the operator and demo stories upload it).
  Owner's decisions (2026-12-07): the new outcomes are the right ones for the grown glossary.
  - `COUNTRY`: was `duplicate_alias` on `country_of_risk`; now `covered_by_name` by the Bloomberg element `country` (no
    proposal).
  - `SHORTNAME`: was `proposed` (a new element `short_name`); now `duplicate_alias` on the Bloomberg `short_name`.
  - `TICKER_NAME`: was `duplicate_alias` on `ticker`; now `left_to_step_06` (its words score 0.5 against `ticker` and the
    Bloomberg `name`: the steward picks at Mapping).
  - Totals: 28 results (27 new elements and one alias), 28 elements written (was 30 and 30).
  - Tests changed to these outcomes: `tests/test_s05_glossary.py` (`test_the_d8_run_answers_every_one_of_the_thirty_columns`,
    the new-elements test no longer lists SHORTNAME, 28 written, the alias-unit test uses SHORTNAME) and
    `tests/test_agent_glossary_builder.py` (no proposal for COUNTRY and TICKER_NAME; 27 new; alias SHORTNAME).
- `tests/test_candidates.py` checks how `candidate_list()` ranks and ties on keys worked out from the 33 elements (the new
  `exch_code` joined the 1/3 tie of "instrument_code"): its glossary is now `fixtures/gold/glossary_v1.json`. No code change.
- `tests/test_no_agent_input_holds_the_whole_glossary.py` builds a 200-element glossary as the seed plus synthetic ones: the
  synthetic count is now `200 - len(seed)` (103), so the glossary is still 200.
- `tests/test_feed_delete.py`: its list of tables with a `feed_id` gains the eight 0055 tables.
- Earlier, by name: `tests/test_api_amaze.py` and `tests/test_demo_seed.py` (97 elements, 83 in security_master),
  `tests/test_migrations.py` (head 0055; the two reviewed nullable checks), `apps/backend-ui/src/phase711.shell.test.tsx`
  (Security master is a built page now).
- **Follow-up (owner):** mock word scoring: a generic word like "name" ties TICKER_NAME with `name`; prefer the specific
  word (`ticker`).
- **The Playwright stories**, changed only where the new D8 outcome required it (owner's rule):
  - `e2e/operator_flow.ts`, `walk()`: the "edit one proposal" click takes only a visible Edit, and an Edit that goes away
    within 5 s is no edit. Why (from the trace): D8's SHORTNAME now maps to `short_name` at 0.95, a pre-accepted card that
    keeps its Edit; while Glossary requests loads, that card is in the page for a moment and the click waited for a button
    that was gone (the operator story ran into its 5-minute limit). Used by the operator and demo stories.
  - `e2e/tests/demo_story.spec.ts`, the Mapping hook: picks `ticker` for TICKER_NAME and approves it (the walk takes the
    first option, `name`, and the rule the story adds by hand at Rules checks `ticker`).
  - Unchanged: `poc_story.spec.ts`, `screens/screens.spec.ts` (neither uses `operator_flow.ts`).

## 9. In-scope mnemonics whose meaning equals an existing seed element (listed, not changed; owner decides before 7.37b)

Each is a new element today (key = mnemonic). "Equal" means the skeleton's description and the seed definition name the
same thing; "close" ones are listed apart.

| Mnemonic (section) | Seed key it would reuse | Note |
|---|---|---|
| `ID_BB_GLOBAL` (A) | `figi` | The FIGI. Also the provider id mastering keys on. |
| `ID_SEDOL1` (A) | `sedol` | `ID_SEDOL2` is a second SEDOL: no seed element. |
| `ID_LEI` (A, J) | `issuer_lei` | J calls it the issuer's LEI. |
| `ID_MIC_PRIM_EXCH` (A, C) | `exchange_mic` | |
| `CRNCY` (C) | `currency` | |
| `QUOTE_CRNCY` (C) | `price_currency` | Quotation currency = the currency the price is quoted in. |
| `CNTRY_OF_RISK` (J) | `country_of_risk` | `COUNTRY_OF_RISK` (C) already reuses it: two columns could not both. |
| `SECURITY_TYP` (B) | `instrument_type` | |
| `MARKET_SECTOR_DES` (B) | `asset_class` | "Equity", "Corp", "Govt": the broad category. |
| `LEGAL_ENTITY` (J) | `issuer_name` | Already read by `ISSUER_NAME`: two columns could not both. |

Close, not equal: `LONG_COMP_NAME` ~ `instrument_name` (company or security name); `SECURITY_TYP2` ~ `instrument_type`
(a second classification); `ID_BB_SEC_NUM_DES` ~ `ticker` (symbol); `SETTLE_CRNCY` ~ `currency` (settlement, not
denomination); `EXCH_CODE`, `EQY_PRIM_SECURITY_COMP_EXCH` ~ `exchange_mic` (Bloomberg codes, not MICs).
