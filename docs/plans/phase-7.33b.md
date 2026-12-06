# Phase 7.33b: a broken rule holds the load, it no longer fails it

Goal (Bhupen): one broken rule must not stop the business. Today the first rule that errors fails the whole scheduled load
(`core/engine/run.py`, `_validated`: `rule_failed`). After this phase it is logged, the other rules run, and the load is held
for a person, with its records kept.

Branch `phase-7.33b` from `main` `95a2eda`. **No model call.** Migration `0048`.

## Tasks

**T1 Rule errors are logged, not fatal (scheduled loads).** In a scheduled load, a rule that raises `RuleFailed` or
`RuleRefused`, or runs past `RULE_TIMEOUT_SECONDS` (`RuleTimedOut`, a `RuleFailed`), is written to the new append-only table
`rule_errors`; the other rules run; the records are written with the flags of the rules that ran; step 15 holds the load
whatever its score (outcome `held_consumers_warned`, reason `rule_error`, naming the rules), and its consumers are warned as for
any held load ("the data released earlier stays available"). A go-live test load (and the pipeline's dry test load) still
fails on a rule error: `test_failed_held` and `failed_at_test_load`, so a broken rule never passes go-live.

Migration 0048:
- `rule_errors` (id, created_at, feed_id, load_id, rule_key, error, at). Unique (load_id, rule_key). Append-only: UPDATE,
  DELETE and TRUNCATE refused (`amaze_refuse_update_delete`, `amaze_refuse_truncate`); a DELETE only while
  `amaze_delete_feed()` deletes the row's own feed (it has a `feed_id`, so `amaze_may_delete()` needs no new branch).
  `trg_rule_errors_a_guard`: the load is a **scheduled** load of the same feed and still **received** (written while it runs).
- **The one check changed:** `amaze_guard_load_certification()` (0019 G14, as 0034 left it). Before: the outcome must be
  `released` when score >= threshold, else `held_consumers_warned`. After: `held_consumers_warned` when the load has a
  `rule_errors` row, whatever the score; otherwise exactly as before. So held above the threshold is allowed only with a rule
  error, and released with a rule error is refused. Why: a rule that did not run cannot vouch for the rows, so the score alone
  cannot release the load. A load with no rule error certifies exactly as today (a test proves it).
- `amaze_delete_feed()` (as 0047 left it) also deletes the feed's `rule_errors`, before its records and loads.
- Downgrade stops, naming 0048, while a `rule_errors` row exists; otherwise it restores 0034's certification function and
  0047's delete function.

Tests: one rule errors and two others flag rows (held, the two rules' flags on the records, one `rule_errors` row); a timeout is
logged the same way; no error and a score above the threshold is released as before; an error and a score above the threshold
is held; the database refuses held-above-threshold with no `rule_errors` row; a go-live test load with a broken rule is
`test_failed_held`; deleting the feed deletes its `rule_errors`; the downgrade refusal.

**T2 People see it and can act.** The Exception manager lists one group per rule error of a held load, "Rule error:
<rule_key>", with the error text, status open. The feed page's Loads section and Monitoring say "Held: rule error" (red, as any
held load). The rule is fixed through a new rule version and go-live, and the load is rerun with the existing rerun. The SLA
"failed" event opens for this load as for any held load (no change: `FAILED_STATUSES` holds `held`).

Tests: the Exception manager lists the group; Monitoring's reason; the SLA failed breach opens; a rerun after the fix releases.

**T3 The program matches again.** The generated program (`core/engine/program.py`) holds the file with reason `rule_error`
when any rule function logged an error, still returning the records with the flags of the rules that ran, and stops each rule
function after `RULE_TIMEOUT_SECONDS` (one `exception_log` row). The PySpark text matches (its timeout is a job-group cancel).

Tests (`tests/test_feed_program.py`): on an injected failing rule, the program and the engine give the same held reason, the
same rule keys in `exception_log` and the validated stage's rule errors, and the same flags for the rules that ran; a slow rule
times out in the program.

Out of scope: go_live_test loads (they keep failing); a new action or endpoint; a model call.

## Assumptions (none changes scope)

1. `rule_errors` also has `feed_id` (for the feed delete and `amaze_may_delete()`), and one row per load and rule key.
2. No new column on `load_certifications`: the reason `rule_error` is the existence of the load's `rule_errors` rows. Step 15's
   `HeldConsumersWarned` gains `reason` (`below_threshold` or `rule_error`) and `rule_errors` (the keys); the notice names them.
3. Only a **scheduled** load (reruns included: they are scheduled) carries on after a rule error. Any other plan, the go-live
   test load and the pipeline's dry test load included, fails on it as before.
4. The rows are written by `record_load()` inside the engine's savepoint, with the records and before the load leaves
   `received`. The validated stage's detail lists them too (`rule_errors`: rule key, error, at). If step 15 or 20 is refused, the
   savepoint is rolled back with the rows and the load fails naming that step, as today; the stage detail keeps the errors.
5. A rule-error group in the Exception manager: `kind` `rule_error` (others `exceptions`), `group_key` `rule_error:<rule_key>`,
   `description` "Rule error: <rule_key>. <error>", no pattern, no rows, no samples, group state open; its status comes from the
   load's reruns like any group (a released rerun closes it). The page's existing buttons apply: Propose and Approve find
   nothing to do for it (no flagged rows, no fix), Rerun works per load. The feed page's Exceptions section (flag groups) is
   unchanged.
6. **The existing rerun needed one condition, no new endpoint or action.** `start_rerun()` refuses `nothing_resolved_since`
   unless a waiver or an exception transformation was approved since the load (or its last rerun). A held load with rule
   errors also counts as resolved once a go-live newer than that exists (the rule's fix went live). Without this the existing
   rerun could not reach the case; with it nothing else changes.
7. Monitoring: when the latest scheduled load is held and has rule errors, the red reason is "Held: rule error" (instead of
   "Latest load held"); the alert says "rule error: <keys>".
8. The Loads section's certification line says "Held: rule error" with each rule key and error; `LoadOnPage` gains
   `rule_errors`.
9. The program's time limit is `RULE_TIMEOUT_SECONDS = 5` (the setting's default), overridable by `main(path,
   rule_timeout_seconds=...)`: the code text must not depend on a deployment's settings. Generated code changes again, so a feed
   runs the pipeline again before its next go-live.
10. The program does not run the duplicate-key flag as a rule: unchanged from 7.33a.

## Files

`migrations/versions/0048_rule_errors.py` (new), `core/repositories/tables.py`, `core/repositories/rule_errors.py` (new),
`core/engine/run.py`, `core/steps/s15_certify.py`, `core/steps/exception_manager.py`, `core/steps/exceptions.py`,
`core/steps/monitoring.py`, `core/steps/feed_page.py`, `core/engine/program.py`, `apps/backend-ui/src/api.ts`,
`apps/backend-ui/src/views/LoadsSection.tsx`, tests, `BUILD_PLAN.md`, `CLAUDE.md`, `docs/ui-polish.md`.

## Done when

`pytest -q -n 6`, the backend UI suite, the PoC story (`REQUIRE_FOUR_EYES=true`), the operator story, the demo story and the
screens run pass; `tests/test_demo_data_scores.py` passes unchanged. One commit. Do not merge or push. Run `alembic upgrade head`
on dev and on Replit (migration 0048).
