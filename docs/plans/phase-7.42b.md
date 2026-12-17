# Phase 7.42b: flag rows with no ISIN, CUSIP or CINS

Branch `phase-7.42b` from `main` (head `bdd4e6c`). Model: Sonnet 5.5. No migration, no model call added, no new fixture.

## Why

Bhupen's security master (`fixtures/bbg/BBG_Security_master.xlsx`) has 23 rows with no `ID_ISIN`, no `ID_CUSIP` and no
`ID_CINS`. Every row trades in the US (exchange codes UN, UW, UV), so every row should have at least one. Amaze does not flag
them today: no rule covers a row with all three blank, and the 7.42 offers only check a code's length when it is present.
Masoom's decision: Amaze flags them, and the demo story keeps its shape with the bbg story's release threshold at 80.

The 23 rows (data rows, 1-based, header not counted; the same rows in `BBG_Security_master_v2.xlsx`; checked by running the
SQL below in the sandbox on both files): 12, 17, 35, 38, 53, 54, 55, 57, 79, 93, 97, 103, 107, 108, 138, 141, 159, 160, 162,
174, 180, 186, 199.

## T1. The rule offer "one identifier"

`feed_offers(element_keys)` (`core/steps/rule_candidates.py`) also returns one offer when the feed maps at least two of
`("isin", "cusip", "id_cins")`:

- `template="one_identifier"`, `rule_key="one_identifier"`, `element_keys` = the mapped ones, in that order;
- description names only the mapped ones: "Every row has an ISIN, a CUSIP or a CINS." (three), "Every row has an ISIN or a
  CUSIP." (two; the same pattern for the other pairs);
- SQL: one plain SELECT with `_row`; a row is flagged when every mapped one is blank (NULL or only spaces):
  `SELECT _row FROM curated WHERE ("isin" IS NULL OR trim("isin") = '') AND ("cusip" IS NULL OR trim("cusip") = '') AND ("id_cins" IS NULL OR trim("id_cins") = '')`
  (identifiers through `quoted()`);
- offered in both branches of `feed_offers()`, after the one-row-per offers.

The RuleRecommenderAgent proposes it like any other offer through `Agent.run()`. The mock (`ports/llm/mock_rules.py:
rule_recommender`) turns every offered template into a rule as it is, so it needs no change. The prompt files
(`rule_recommender.v1/v2.yaml`) describe "one template for rows that repeat a key" in general words and name no template, so
no new prompt version is saved. A person approves it like any other rule proposal.

Tests first: the five of the plan (`tests/test_rule_candidates.py`, and one for the real files in the sandbox).

Out of scope: a profile issue for blanks; the 7.42 "present only for complete columns" policy; "CUSIP required when the
exchange is a US one" (a when/then rule, phase 7.43); SEDOL, FIGI or any other identifier; any change to waivers or trust
scores.

## T2. The bbg story at threshold 80

- `servers()` in `e2e/playwright.config.ts` takes an optional env; `e2e/playwright.bbg.config.ts` passes
  `TRUST_RELEASE_THRESHOLD=80`. Product default (90) and every other story unchanged.
- `e2e/tests/bbg_story.spec.ts`: `approveAll()` approves every open card, so it approves `one_identifier` already; the Rules
  step also asserts its back-test line.
- Expected figures (from the fixtures):

| Load | Flagged | Expected text |
|---|---|---|
| Day one (v1) | 4 + 23 = 27 | `trust 86.5 (threshold 80.0): released` |
| Day two (v2, code version 2) | 24 USd + 4 lengths + 4 copied PARSEKYABLE_DES + 23, less 4 counted twice = 51 | `trust 74.5 (threshold 80.0): held` |
| Rerun after the USd waiver | 4 + 4 + 23 - 1 = 30 | `Rerun released: trust 85.0 (it was 74.5); 24 rows waived` |

- The held day-two load shows a `one_identifier` group of 23 rows in the exception manager; Eden refers it to the provider
  with the groups the story already refers.
- If a run gives other numbers, stop and report them; no assertion is changed to fit a number that is not explained.

## T3. The rest of the suite

Any existing feed that maps two of `isin`, `cusip`, `id_cins` now also gets the offer. Targeted runs of the tests of
`rule_candidates.py`, the rule step, the mock and the demo scores. A changed expectation is listed in the report (file, test,
old, new, why); no assertion is removed or loosened. The full suite is run by Masoom.

## Assumptions

1. A1: the element key of CINS is `id_cins` (`fixtures/bbg/bbg_glossary_upload.csv`, line 13).
2. A2: "blank" in the SQL is NULL or an all-space string; the engine already turns an empty cell into NULL, so the `trim`
   branch is the plan's own belt and braces (and what test 5 checks).
3. A3: the rule's flag share (23 of 200) is far below `MAX_SHARE` (0.5), so it is `kept`, not `returned`.
5. A5 (found in T3): the agent's input holds at most `MAX_TEMPLATES` (5) feed templates, and a security master already gets five
   `one_row_per_*` offers, so a sixth was refused. `core/domain/rules.py` gets `MAX_FEED_TEMPLATES = 6` for `feed_templates`
   (the per-element cap is unchanged).
6. A6 (found in T2): the rerun says "21 rows waived", not 24. A waived row is one with no flag left
   (`core/domain/load.py`); rows 38, 54 and 174 are USd rows that still fail `one_identifier`, so they stay flagged. The trust
   scores are as planned (86.5, 74.5, 85.0).
4. A4: `tests/test_bbg_rules.py` asserts `max(flagged.values()) <= 10`; the new rule flags 23 in its back-test, so that
   assertion needs the new rule as its one named exception (the other rules keep the limit of 10).
