# Phase 7.38 — Describe a rule in words

Branch `phase-7.38` from `main` `61d632a`. Owner's request: someone who does not know SQL can add a rule. In Rules -> Add
rule the person describes the rule in words; an agent turns the words into a structured rule spec (never SQL); code
compiles the spec to the rule's SQL; the person sees the finished query and every row it flags, then adds it. **Agents
propose, people decide, code writes the SQL.**

One new model call: the `RuleBuilderAgent` (A2, prompt `rule_builder.v1`). No model call in the compiler, the preview, the
back-test or the add. Migration `0058`.

## 1. What was read first

- `core/domain/query.py`, `core/engine/query_compile.py`, `agents/query_builder.py` (7.27): the spec, the per-type operators
  (`ALLOWED_OPERATORS`), the value casts (`_cast`), and the agent's `normalise()` (a filter that does not compile is dropped
  and said in the notes).
- `core/steps/rule_rows.py` (7.20): `draft_rows()` runs one rule's SQL in the locked sandbox on the feed's latest fetched file,
  with no session, through the feed's current mappings and transformations, and returns every row with `passes`, counts,
  paging and (7.30) the failing values of one column.
- `core/steps/s09_rules.py` `check_manual_rule()` and `core/steps/onboarding.py` `manual_rule_input()`,
  `checked_rule_payload()`, `add_item()` (7.12 T7): a person's rule is read, back-tested with no connection held, then written
  as a `manual` `rule` proposal (author, no logged call) for the steward, then the checker.
- `core/engine/sandbox.py` (`check_rule_sql`: one plain SELECT, `_row`, only declared `ref_` tables), 7.32b's
  `reference_offers()` / `check_offered()` / `read_references()`, 7.33b (a rule error in a scheduled load holds it).

## 2. Assumptions the prompt leaves open

| # | Assumption | Changes scope? |
|---|---|---|
| A1 | **The feed page has no Add rule today** (`RulesSection.tsx` has Propose rules and the decisions only; every manual item goes through an onboarding at its step). "Add rule (onboarding step and feed page)" therefore means building a manual rule path for a registered feed outside an onboarding: a new endpoint and a form on the feed page. | **Yes: asked.** See section 3. |
| A2 | The agent's proposal needs a proposal kind of its own, `rule_spec`: migration 0058 re-creates `ck_proposals_kind` (every old kind stays valid) and adds `ck_proposals_names_a_rule_spec` (no feed column, no requirement; payload `feed_id`, `feed_code`, `asked_by`, `spec`). Like `query_spec`, it has no `feed_id`, so it never shows in a feed's proposal lists and `amaze_delete_feed()` is untouched. | No (mechanics of rule 4). |
| A3 | "Add item stays disabled until the preview has run on the current chips" is also enforced by the server: each preview is a row of a new append-only table `rule_previews` (the rule_spec proposal, who, the compiled SQL and its SHA-256, the spec, the file it ran on, rows, flagged). Add with a spec is refused, typed `preview_required` (409), unless the **latest** preview of that proposal by that person has exactly the SQL the submitted spec compiles to. A guard trigger: a preview names a pending `rule_spec` proposal and its asker. | No (mechanics). |
| A4 | Approver of the `rule_spec` proposal: "the person who asked". Backend users do not hold `requester`, so its `approver_roles` are `("data_steward",)` (the first role of a rule) and code checks `asked_by` = the caller (typed `not_your_rule_spec`, 403). Building a rule from words therefore needs `data_steward`; a checker-only user still has Pick a template and Write the SQL myself. | No. |
| A5 | "Abandon" is: Cancel, switching How away from Describe it, or Build rule again with new words. Each rejects the pending `rule_spec` (note `abandoned`) through `POST .../rule-specs/{id}/abandon`, asker only. A tab closed without Cancel leaves it pending, as 7.27's query proposals are. | No. |
| A6 | "The proposal records the spec and whether the person changed it": the `rule` proposal's payload gains `spec`, `spec_edited` and `built_from` (the `rule_spec` id), left out when absent so every other rule payload is unchanged. The `rule_spec` proposal is approved in the add's transaction, note `edited` when the added spec differs from the agent's. An Edit of the rule's SQL later (the 7.12 edit path) writes a payload without `spec`: the SQL is then the person's own. | No. |
| A7 | String operators in a rule are **exact** (case-sensitive): `=`, `!=`, `in`, `contains`, `starts_with` as written. (7.27's consumer filters are case-insensitive; a data-quality rule on `usd` vs `USD` should flag it.) | No. |
| A8 | `one_row_per`: a row with an empty key column has no key and is never flagged (the null policy). The 6 template `one_row_per_key` is unchanged. | No. |
| A9 | "Within the existing candidate limit": the agent is sent only the feed's own mapped elements (key, name, type, definition, unit), never glossary candidates; at most `MAX_RULE_ELEMENTS` = 100 (more is cut, in mapping order, and said in a note). Sample values (at most 5 per text column, from the latest file's profile) only when `SEND_SAMPLE_VALUES`. | No. |
| A10 | Suggested rule key: the mock writes `<column>_in_whole_lots` for "a multiple of 100" (the name of the 6 template that means the same), so the demo's lot-size rule keeps the key `lot_size_in_whole_lots`; every other key is `<column>_<words>`. The key and description stay editable; code turns a key into snake case and falls back to `described_rule` when nothing is left (amended after the review: a second fallback rule on the same feed is the typed `ItemAlreadyPending`, 409, until the person edits the key, which the form shows). | No. |
| A11 | Preview paging re-runs the stored SQL on the stored file for each page (no write, no session during the run); only the first run (Preview affected rows) writes a `rule_previews` row. | No. |
| A12 | Limits: at most 10 conditions, 50 values for `in`, 5 columns for `one_row_per`, 200 characters per text value; a text value with a control character (U+0000 to U+001F, U+007F) is `bad_value`. | No. |

## 3. The open decision (A1)

The prompt names the feed page. Options:

1. **Onboarding Rules step only.** Describe it is added to the onboarding's Add rule. The feed page shows the added rule and its
   SQL (it already lists every rule's SQL); it gets no Add rule.
2. **Also build Add rule on the feed page.** A new `POST /api/amaze/feeds/{feed_id}/rules/manual` (a manual rule proposal for a
   registered feed outside an onboarding: same back-test, same payload, same steward-then-checker decisions) and an Add rule form
   in the feed page's Rules section with the three ways (Describe it, Pick a template, Write the SQL myself).

**Decision (owner, 2026-12-08): option 1, onboarding only.** Describe it goes in the onboarding's Add rule at the Rules
step. The feed page gets no Add rule; it shows the added rule and its SQL as it already does. Follow-up (logged in
`docs/ui-polish.md`): "Add rule (all three ways) on a live feed's page, ending in a new go-live".

**Decision (owner, 2026-12-08) on A3: the table and its trigger**, with these conditions:

1. A `rule_previews` row records the person, the `rule_spec` proposal, the compiled SQL's SHA-256 (and the SQL), the file it
   ran on (the `source_fetches` row and the file's SHA-256) and the counts shown (rows, flagged).
2. Add is refused (`preview_required`) unless the **latest** preview of that proposal is by the same person, has exactly the
   SQL being added, and ran on the feed's **current** latest fetched file. A newer file since the preview needs a new preview.
3. Previews are deleted with their feed by a new `amaze_delete_feed()` (`rule_previews.feed_id`); the downgrade stops while a
   `rule_spec` proposal or a preview exists. Existing guards change only as far as the new kind needs, each listed in
   section 9. The `rule_spec` proposals themselves have no `feed_id` (A2) and stay, with their logged calls, as 7.27's
   `query_spec` proposals do.

## 4. T1 — the rule spec and its compiler

`core/domain/rule_spec.py`: `RuleSpec(combine: all | any, conditions: list[Condition])` describes a **good** row; the rule flags
the rows that break it. `combine = all`: a row is flagged when it breaks any condition; `any`: when it breaks every condition.
A `Condition` is flat, so the spec is an output schema in Azure's strict mode (every property required, `X | None` for a
nullable one, no default, no bound):

| kind | fields used | meaning (a good row) |
|---|---|---|
| `value` | `column`, `op`, `value`, `value2`, `values` | the column meets the operator: 7.27's `ALLOWED_OPERATORS` by type, plus `multiple_of` (integer, decimal) |
| `compare` | `column`, `op`, `other_column` | `column op other_column`; both of one type; ordered ops for ordered types, `=`/`!=` for string and boolean |
| `one_row_per` | `columns` | the combination of these columns appears once |
| `exists_in` | `column`, `feed_code`, `element_key` | the value is among that feed's released values (7.32b; only `reference_offers()`) |

**Null policy** (docstring and UI): an empty value passes every condition except `is_null` ("must be empty") and `not_null`
("must be present").

`core/engine/rule_compile.py` `compile_rule(spec, columns, allowed_references)` (pure: no session, no clock, no model) returns
`CompiledRule(sql, element_keys, references, spec)` or a typed refusal: `unknown_column`, `bad_operator_for_type`, `bad_value`,
`type_mismatch`, `bad_spec`, `reference_not_allowed`. The SQL is exactly `SELECT _row FROM curated WHERE <flag>`, where each
condition's "breaks" predicate is a fixed fragment chosen by kind, operator and type:

| condition | breaks when |
|---|---|
| `not_null` / `is_null` | `c IS NULL` / `c IS NOT NULL` |
| `=` `!=` `<` `<=` `>` `>=` | `c IS NOT NULL AND c <complement> v` (`=` -> `<>`, `<` -> `>=`, ...) |
| `between` | `c IS NOT NULL AND c NOT BETWEEN v AND w` |
| `in` | `c IS NOT NULL AND c NOT IN (v1, ...)` |
| `contains` / `starts_with` | `c IS NOT NULL AND NOT contains(c, v)` / `NOT starts_with(c, v)` |
| `multiple_of` | `c IS NOT NULL AND c % v <> 0` (v > 0) |
| `compare` | `c IS NOT NULL AND d IS NOT NULL AND c <complement> d` |
| `one_row_per` | `_row IN (SELECT _row FROM (SELECT _row, count(*) OVER (PARTITION BY a, b) AS n FROM curated WHERE a IS NOT NULL AND b IS NOT NULL) WHERE n > 1)` |
| `exists_in` | `c IS NOT NULL AND c NOT IN (SELECT value FROM "ref_<feed>_<element>")` |

Identifiers through the engine's `quoted()`. Values validated by 7.27's casts (`_cast`) and written as literals: text through
the engine's `literal()` (quotes doubled; DuckDB has no backslash escapes), integers as digits, decimals as
`CAST('<digits>' AS DECIMAL(38,10))`, dates `DATE '<iso>'`, datetimes `TIMESTAMP '<iso>'`, booleans `true`/`false`. No text from
a person or a model enters the SQL except validated values. Element keys in order of first use; references in order.

Tests (`tests/test_rule_compile.py`): every operator per type, `multiple_of` included, run in the sandbox on a small curated
table with the expected `_row`s; column comparison and `type_mismatch`; `one_row_per`; `exists_in` declares its reference and
runs against a loaded reference table; `reference_not_allowed`; the null policy (empty values pass, except the two); injection
attempts in values (quote, `;`, `--`, `/* */`, unicode, a control character) refused or escaped, the compiled SQL passing
`check_rule_sql()` and flagging only the expected rows; every refusal.

## 5. T2 — the RuleBuilderAgent

`agents/rule_builder.py`, like `QueryBuilderAgent`: A2, `approver_roles ("data_steward",)` (A4), prompt `rule_builder.v1`.
Input (`core/domain/rule_spec.py`): `request`, `feed_code`, `feed_name`, `elements` (key, name, data type, definition, unit,
`values` only when `SEND_SAMPLE_VALUES`), `references` (the 7.32b offers). `asked_by` and `feed_id` are `Field(exclude=True)`:
never sent or stored. Output: `spec`, `rule_key`, `description`, `notes`; no SQL in the schema. `to_proposals()` normalises: each
condition is compiled alone; an unknown column, a bad operator or a bad value is dropped and said in a note; a phrase that
cannot be mapped is a note, never a condition. One `rule_spec` proposal (no feed column; payload names the feed).

`core/steps/rule_describe.py`: `build_input()` (read only: the feed registered and mapped, the caller a data steward),
`record_build()` (`Agent.run(before_write=...)`: the feed row locked and its mappings checked again, as step 09 does; no session
held during the call; rule 4 logs the call).

The mock (`ports/llm/mock_rules.py` `rule_builder`) maps, deterministically, from the input only: "volume is not negative",
"close price between 0 and 10000", "high is at least low", "one row per isin and price date", "currency is one of USD, EUR, GBP",
"issuer name must be present", "lot size is a multiple of 100", "isin exists in syn_bond_reference". Anything else is a note.

Tests (`tests/test_agent_rule_builder.py`): each phrase gives the expected spec; an unmappable phrase is a note only; no sample
values unless `SEND_SAMPLE_VALUES`; the call is logged (one `proposal_log` row, provider, model, prompt version); the agent's
input holds only the feed's mapped elements; a condition that does not compile is dropped with a note.

## 6. T3 — Add rule: Describe it

API (`apps/api/routers/rule_describe.py`, every route a backend user). Since the owner chose onboarding only (section 3), the
routes hang off the onboarding: `describing_feed()` refuses a rejected onboarding (`onboarding_rejected`) and any step but
Rules (`StepNotEnterable`, 409); the feed must be registered and mapped.

| Route | What |
|---|---|
| `POST /api/amaze/onboardings/{id}/rule-specs` `{request}` | the agent's proposal and its compiled query (`rule_spec_built`), with the feed's columns, offered references and the operators by type for the chips |
| `POST /api/amaze/onboardings/{id}/rule-specs/compile` `{spec}` | code only, no model, no write: `rule_compiled` or the refusal |
| `POST /api/amaze/onboardings/{id}/rule-specs/{spec_id}/preview` `{spec, size}` | compile, run on the latest file (7.20's draft path, no session during the run), write one `rule_previews` row: `rule_previewed` (preview id, SQL, rows shown) |
| `GET /api/amaze/onboardings/{id}/rule-previews/{preview_id}/rows?page=&size=&column=` | the same SQL on the same file, another page; no write |
| `POST /api/amaze/onboardings/{id}/rule-specs/{spec_id}/abandon` | the asker rejects it (`abandoned`); any step |

Add: `ManualRule` gains `spec` and `built_from` (with `rule_key` and `description`; no `sql`, `template`, `element_keys` or
`references`: they come from the compiler). `manual_rule_input()` compiles the spec against the feed's mapped elements and the
offered references and checks the preview (read); the back-test runs with no connection (`check_manual_rule()`, unchanged: a
refusal such as "more than half flagged" is a 422 and nothing is stored); `add_item()` checks the preview again under the lock,
writes the manual rule proposal (payload as today plus `spec`, `spec_edited`, `built_from`) and approves the `rule_spec` in the
same transaction. The stored rule's SQL is the previewed SQL. Then the steward's and the checker's decisions, as today.

UI (`apps/backend-ui/src/views/steps/DescribeRule.tsx`, used by `AddItem.tsx`'s rule form): How = **Describe it** (default),
Pick a template, Write the SQL myself. Describe it: the words, **Build rule**, the agent's notes, one chip per condition (column,
operator, value(s) editable; remove), all/any, an editable rule key and description, the null policy in words. **Query**: the
compiled SQL, read only, with Copy, recompiled by the server on every chip edit (no model call). **Preview affected rows**:
"Flags x of y rows", the Value | Rows table, every flagged row with its row number and the rule's columns, paged, with "Show
all columns". **Add item** is disabled until the preview has run on the current chips; any edit clears the preview.

Tests: pytest `tests/test_rule_describe.py`: words -> spec -> SQL -> preview (every flagged row, paged, row numbers right) ->
stored rule, its SQL equal to the previewed SQL; add without a preview and after an edit refused (`preview_required`); a refused
back-test stores nothing (and leaves the `rule_spec` pending); not the asker refused; abandon rejects; the `rule_spec` approved
`edited` when the chips changed. vitest `DescribeRule.test.tsx` and `AddItem.test.tsx`: Describe it is the default; chips edit;
the Query panel is read only and follows the chips; Add item disabled until the preview and again after an edit; the paged
row list.

## 7. T4 — the generated program

No change to `core/engine/program.py`, `codegen.py` or `scheduling.py`. `tests/test_rule_describe_program.py`: the bond feed
onboarded on the mock with "lot size is a multiple of 100" added by Describe it; the generated program and the engine give
the same records and flags on every bond variant (7.33a's equivalence check).

## 8. T5 — demo

The local `Claude outputs/Amaze-demo-script-v3.md` (git-ignored), Part 7: the lot-size step becomes Describe it ("lot size is a
multiple of 100", the chips, the Query panel, Preview affected rows, Add item). `tests/test_demo_data_scores.py` unchanged
(98.8 / 86.6).

## 9. Migration 0058

Changes to existing guards (nothing else changes):

| What | Change |
|---|---|
| `ck_proposals_kind` | re-created: 0045's kinds plus `rule_spec` (every old kind stays valid) |
| `amaze_delete_feed()` | new version (0057's, plus one `DELETE FROM rule_previews WHERE feed_id = p_feed` before the proposals) |

New: `ck_proposals_names_a_rule_spec` (a `rule_spec` has no feed column and no requirement; its payload names `feed_id`,
`feed_code`, `asked_by` as non-blank strings and `spec` as an object); table `rule_previews` (id, created_at, feed_id,
proposal_id -> proposals, user_id, sql, sql_sha256, spec, fetch_id -> source_fetches, file_sha256, rows, flagged), append-only,
deleted with its feed (0027's `amaze_may_delete()` already allows it through `feed_id`); trigger
`amaze_guard_rule_preview()`: the proposal is a pending `rule_spec` of this feed, the user is its asker, the fetch is a fetched
row of this feed, `sql_sha256` is the SHA-256 of `sql`. Downgrade stops, naming 0058, while a `rule_spec` proposal or a preview
exists. PostgreSQL 14 features only.

## 10. Out of scope

Changing the RuleRecommenderAgent's own proposals; rules across more than one other feed; SQL from the agent; the consumer's
query builder.

## 11. Decisions and progress

Decisions: section 3 (owner, 2026-12-08). Additions the review asked to confirm, all code's and never sent to the model:
`RuleBuilderInput.mapping_ids` (checked again in `before_write`, as step 09 does) and `elements_cut` (said in a note, A9); the
preview body's optional `column` (which failing values the Value | Rows table counts, as 7.30's rule rows do). Every write of
Describe it starts with `lock_onboarding()` (7.36e; a rejected onboarding is `onboarding_rejected`): the build's
`before_write`, the preview's write and abandon; Add item already does.

| Task | RED | GREEN |
|---|---|---|
| T1 compiler | `ImportError while importing test module ...test_rule_compile.py` (1 error) | `129 passed`; after the review `134 passed` (two operator rows, the value that failed) |
| T2 agent | `ImportError ...` (1 error); then the review's note: `1 failed, 30 deselected` | `30 passed`; after the review `31 passed` |
| T3 API and database | `13 failed, 12 passed` | `25 passed`; the under-the-lock test passes, and fails (`DID NOT RAISE PreviewRequired`) with the recheck removed |
| T3 UI | `6 failed (6)`; the review's chip bug `1 failed, 6 passed` | `18 passed`, then `19 passed` with AddItem |
| T4 program | no production change: passed on first run | `1 passed` |
| T5 demo | the local script's Part 7 step | `tests/test_demo_data_scores.py` unchanged: `6 passed` |

Changed existing tests (each because the phase asked for it): `AddItem.test.tsx` (Describe it is the default: the template and
SQL tests choose their way first), `test_domain_models.py`, `test_prompts.py`, `test_mock_rules.py`, `test_migrations.py` (the
new kind, agent, rule, head and reviewed check).

Also changed after the review and the full runs: `tests/test_concurrency.py` (no connection held during the RuleBuilderAgent's
call or the preview's sandbox run); `tests/test_feed_delete.py` (`rule_previews` added to `DIRECT`: the guard test that lists
every table with a `feed_id` failed until it was, `1 failed, 5574 passed`); `apps/backend-ui/src/views/RuleRowsPanel.test.tsx`
(a pre-existing 7.20 race: the rule's description is shown only once the rows answer arrives, but the test read it
synchronously; it failed once under load, `1 failed | 606 passed`, and passed 5 of 5 alone; now awaited).

Deviation (recorded): `core/steps/rule_rows.py` gained `draft_plan()`, the draft branch of `rule_rows_plan()` taken out
unchanged so the preview runs 7.20's path; `apps/backend-ui/src/views/RuleRowsPanel.tsx` exports `Rows` and `Distribution`.
