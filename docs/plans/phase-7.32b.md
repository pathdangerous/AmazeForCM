# Phase 7.32b: a rule checks a column against another feed's released data

Goal (Bhupen): "When I load trades, the security has to exist in the security master." A rule can check a column of its feed
against the released data of another feed.

Branch `phase-7.32b` from `main` `b0efea3`. **No model call.** Migration `0050`.

## Tasks

**T1 A rule can declare a reference.** A rule may declare `references`: a list of `(feed_code, element_key)`. Before the
sandbox is locked, each becomes a read-only table `ref_<feed_code>_<element_key>` with one column `value`: the distinct values
of that element in the referenced feed's latest released load. Code reads them from `standard_records` before the run, and they
reach DuckDB as a bind parameter, never as text. After the tables are loaded, `Sandbox.lock()` runs as before. The rule is still
exactly one plain SELECT with `_row`, and file and network access stay off. A rule may read only the `ref_` tables it declares;
any other `ref_` name is refused (`sql_refused` in the rule-rows answer).

Storage:
- The rule proposal's payload gets the key `references`, a list of `{feed_code, element_key}`. The key is left out when the
  list is empty, so every agent payload stays byte-identical.
- The `rules` row gets the column `rule_references jsonb NOT NULL DEFAULT '[]'`, CHECK: an array.

Migration 0050:
- adds that column;
- replaces `amaze_require_rule_matches_proposal()` with one more comparison:
  `COALESCE(payload -> 'references', '[]') IS DISTINCT FROM NEW.rule_references` is refused. Nothing else in the trigger
  changes, so there is no reason to stop.
- The downgrade stops while a `rules` row declares a reference.

Tests:
- a rule that reads its declared reference flags the rows whose value is missing from it;
- an undeclared `ref_` table is refused;
- a reference to a feed with no released load is the typed `reference_not_released`;
- code reads the values (the rule's SQL never does);
- the sandbox is locked when the rule runs.

**T2 A template, and the manual path.**
- A new template, `exists_in_feed` ("<element> exists in <feed code>"). Rules → Add → "Pick a template" offers it only for an
  element that one of the feed's load dependencies (7.32a) also has in its released product.
- "Write the SQL myself" lets the person tick references from the same list.
- The agent's input and proposals are unchanged: the mock offers nothing new, so no story's proposals move.
- `check_manual_rule()`, the agent's back-test and `rule_rows.draft_rows()` load the declared references the same way.

Tests:
- the template is offered only when such a dependency exists;
- a manual rule with a ticked reference back-tests;
- the rule-rows panel shows its flagged rows and value counts.

**T3 In a load.**
- A scheduled load runs the rule with the references read when the load starts (`plan_load()`).
- If a referenced feed has no released load, the rule is a rule error (7.33b): its `rule_errors` row reads "reference not
  released: <feed code>", the other rules run, and the load is held.
- A go-live test load fails on it, as on any rule error.

Tests:
- reference released: the rows are flagged and the load is certified as usual;
- reference not released: a `rule_errors` row is written and the load is held;
- the go-live test load fails.

**T4 The generated program.**
- The 7.33a program declares each rule's references and takes them in `main(path, refs={name: [values]})`.
- A missing reference is one `exception_log` row, and the file is held, as in the engine.
- The PySpark text matches.

Tests: extend `tests/test_feed_program.py`. With a reference rule, the program and the engine give the same flags, and the
same held reason when the reference is missing.

**Demo.**
- `syn_eod_prices` and `syn_bond_reference` share the identifier elements `isin` and `instrument_id`, but no values:
  - instrument IDs are `SYN-EQ-…` for equities and `SYN-BD-…` for bonds;
  - ISIN bodies run from 100000 for equities and from 500000 for bonds.
- So an `exists_in_feed` rule between them flags every row of the history. The back-test returns a rule that flags more than
  half (`ManualRuleRefused`), and it can't be added.
- A new test, `tests/test_demo_reference_rule.py`, onboards both demo feeds, sets the dependency, adds the rule and records what
  happens. `tests/test_demo_data_scores.py` and the demo script's Part 7 are unchanged, so the four pinned scores stay.

Out of scope:
- references to anything other than a feed's latest released load;
- joins beyond membership;
- the security master;
- an agent proposing a reference rule.

## Assumptions (none changes scope)

1. **Storage.**
   - Payload key `references` (Pydantic `exclude_if` an empty list, so agent payloads do not change).
   - Column `rule_references`, not `references`: that is an SQL reserved word.
   - `RuleProposalPayload`, `RuleTemplateOffer`, `ManualRule`, `Rule` and the engine's `RuleToRun` each gain the field, with
     default empty.
2. **A reference is `(feed_code, element_key)`, both snake names.** Its table is `ref_<feed_code>_<element_key>`. A feed code
   is unique while the feed exists; a deleted or unknown code reads as not released.
3. **The values.**
   - Where they come from: the distinct, non-empty `values ->> element_key` of the feed's latest released load
     (`LoadRepository.latest_released()`).
   - In the table they are cast to the element's glossary type (`TRY_CAST`).
   - Empty values are left out, so `x NOT IN (SELECT value FROM ref_…)` is safe.
   - They are read in full (shortcut: one distinct set in memory per reference).
4. **`reference_not_released`** (a typed `StepResult` naming the feed code and the element) covers three cases: no feed with
   that code, no released load, or a latest released load where no record has a value of the element.
5. **Only declared tables.**
   - `check_rule_sql(sql, references=())` asks DuckDB which tables the statement reads (`duckdb.get_table_names`, which also
     sees `query_table('ref_x')`). A name starting with `ref_` (any case) that is not declared is a `RuleRefused`.
   - An agent's rule declares none, so it may read no `ref_` table.
   - The pipeline's `rule_check` stage passes each rule's own references.
6. **`Sandbox.load_reference()`** works only before `lock()`, like `load_csv()` and `execute()`.
   - One trusted statement, `reference_sql(table, data_type)`, with the values as a bind parameter.
   - The engine, the back-test, the rule rows and the generated code all use the same text, so the generated statements still
     include every statement the engine runs.
7. **Which references a person may choose** (`reference_options(session, feed_id)`). A reference qualifies when all of these
   hold:
   - the referenced feed is in the feed's current load-dependency version (7.32a);
   - that feed has a released load and a product (`ProductRepository.for_feed`);
   - the element is among the product's elements;
   - the feed maps the element.

   A template or ticked reference outside this list is `ManualItemRefused` (422), checked when the rule is added or edited.
   The database does not check it: 0050 changes only what storing the field needs.
8. **The template's SQL:**

   ```sql
   SELECT _row FROM curated WHERE "<e>" IS NOT NULL AND "<e>" NOT IN (SELECT value FROM "ref_<code>_<e>")
   ```
   - Rule key `<e>_exists_in_<code>`, description "<E> exists in <code>.", `element_keys [<e>]`, the template's references
     `[(code, e)]`.
   - An empty value is not flagged: the `present` template covers that.
   - Offered only in the manual list (`_unused_rule_templates()`), never in `rules_input()`, so the agent never sees it.
9. **The back-test without a session.** `RuleRecommenderInput` gains two fields that are left out of what the model is sent and
   what is stored, as `transformations` is: `reference_tables` (the values read) and `declared_references` (per rule key).
   - `manual_rule_input()` fills them.
   - Every function signature the API calls stays the same.
   - A reference not released during a back-test refuses the rule ("reference not released: <code>").
10. **Rule rows.**
    - `rule_rows_plan()` reads the draft's references.
    - `draft_rows()` loads them, and answers the new typed `reference_not_released` when one is not released.
    - An approved rule reads its load's flags, unchanged.
    - `RuleInfo` gains `references`, and the panel names them.
11. **In a load.**
    - `plan_load()` reads every current rule's references into `LoadPlan.references`; so do `engine_plan_for()` and
      `pipeline_plan()` (the dry test load).
    - The validated stage loads them, then locks.
    - A rule with a reference not released does not run. Its error is `reference not released: <code>` (the first such
      reference in the rule's own order), handled exactly as a `RuleFailed`: in a scheduled load a `rule_errors` row, and
      step 15 holds the load; any other load fails `rule_failed`.
12. **The program.**
    - Only a feed with a reference rule gets the new text:
      - `REFERENCE_SQL` and `RULE_REFERENCES`;
      - `main(path, refs=None, rule_timeout_seconds=...)`;
      - the reference tables loaded just before the rules;
      - a rule whose reference is missing from `refs` is logged as `reference not released: <code>` and not run, and the
        file is held `rule_error`.
    - A feed with none gets byte-identical text, so no code hash changes and no pipeline has to run again.
    - Spark builds each reference as a temporary view from a DataFrame.
13. **A referenced feed is not protected from deletion by the reference** (7.32a's `has_dependents` protects it only while it is
    a current dependency). Deleting it, or removing the dependency later, does not change an approved rule: the next load reads
    the reference and, if the feed is gone, holds on a rule error.
14. **No new endpoint and no new committing endpoint.** `POST /onboardings/{id}/items` and the edit take `references`.
    `GET /rules/{id}/rows` gains one outcome. No commit-visibility test is added.
15. **UI:**
    - "Pick a template" lists the `exists_in_feed` offers.
    - "Write the SQL myself" shows one checkbox per option under "Reads other feeds' data" (`StepInputs.rule_references`).
    - The rule-rows panel shows "Reads: <table> (<element> of <code>)" and the `reference_not_released` text.
16. **The demo test** is a new file, so `tests/test_demo_data_scores.py` passes unchanged.

## Files

- **New:** `migrations/versions/0050_rule_references.py`, `core/engine/references.py`, `core/steps/rule_references.py`
- **Changed (core):** `core/repositories/tables.py`, `core/repositories/configuration.py`,
  `core/repositories/standard_records.py`, `core/domain/configuration.py`, `core/domain/rules.py`, `core/domain/manual.py`,
  `core/domain/onboarding.py`, `core/engine/sandbox.py`, `core/engine/run.py`, `core/engine/codegen.py`,
  `core/engine/program.py`, `core/steps/s09_rules.py`, `core/steps/onboarding.py`, `core/steps/rule_rows.py`,
  `core/steps/codegen.py`, `core/steps/pipeline.py`
- **Changed (UI):** `apps/backend-ui/src/api.ts`, `apps/backend-ui/src/views/steps/AddItem.tsx`,
  `apps/backend-ui/src/views/RuleRowsPanel.tsx`
- **Also:** tests, `BUILD_PLAN.md`, `CLAUDE.md`, `docs/ui-polish.md`

## Done when

- These pass:
  - `pytest -q -n 6`;
  - the backend UI suite;
  - the PoC story (`REQUIRE_FOUR_EYES=true`);
  - the operator story;
  - the demo story;
  - the screens run, with a throwaway `SHOTS_SET` deleted afterwards.
- `tests/test_demo_data_scores.py` passes unchanged.
- One commit, not merged or pushed.
- Run `alembic upgrade head` on dev and on Replit (migration 0050).
