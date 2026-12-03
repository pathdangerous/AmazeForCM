# Phase 7.30 plan: demo feedback

Branch `phase-7.30` from `main` `29046e8`. No model call is added. Each task is test first (RED line), then the least code that
passes (GREEN line). A file a task does not need is a recorded deviation.

**Status: built.** Q1 and Q2 are answered; the bond score gap was settled by adding the rule by hand (below).

## Decisions (answers to the questions below)

- **Q1: A.** The generator moves to `scripts/make_demo_data.py` (**planned deviation**), unchanged except for `ABC`. Tests build
  the workbooks in `tmp_path`; nothing generated is committed. Order: (1) a score test against today's generator, and stop with
  the actual values if they are not 99.2 / 88.6 / 98.8 / 86.6; (2) add `ABC` to every `SYN_Bond_Reference` variant; (3) rerun
  the score test unchanged and assert `ABC` is cannot-map at the mapping step. Then rebuild the local zip and edit the local
  demo script.
- **Q2: A.** Hold is decidable only during onboarding, including after going back to Mapping. After go-live the feed page shows
  "on hold: not loaded, decision pending" as information, with no button and nothing that looks actionable. The gap goes in
  `docs/ui-polish.md`.
- The eight assumptions stand. Stop only if one touches a `CLAUDE.md` rule, a trigger or the Playwright stories.

## T5 step 1 result (`tests/test_demo_data_scores.py`, generator unchanged)

| Feed | Stated v1 / v2 | Measured v1 / v2 |
|---|---|---|
| `syn_eod_prices` | 99.2 / 88.6 | 99.2 / 88.6 |
| `syn_bond_reference` | 98.8 / 86.6 | 98.8 / **95.1** (released, not held) |

Cause: no "lot size is a multiple of 100" rule is proposed. `core/steps/rule_candidates.py` offers `in_whole_lots` only for the
element `volume` (`LOT_ELEMENTS`), and `ROUND_LOT` maps to `lot_size`. So only the 4 rows missing ISSUER are flagged (78 of 82),
not the 7 rows with a lot of 250. Nothing was changed to make the number match.

**Decision: A (rule by hand).** The demo and the test add `lot_size_in_whole_lots` through Rules, Add rule, "Write the SQL myself"
(`SELECT _row FROM curated WHERE "lot_size" % 100 <> 0`). Measured then: bond 98.8 / 86.6 (11 of 82 rows), unchanged after `ABC`.
`rule_candidates.py` is unchanged; the missing offer is logged in `docs/ui-polish.md`.

## Deviations

- Planned: `scripts/make_demo_data.py` and `tests/test_demo_data_scores.py` (new).
- T3: `GET .../mapping-samples` sits in `apps/api/routers/rule_rows.py`; `n` is capped at 20 by the API. The "link" is a button with
  the link role, so a decided mapping still has no action button.
- T4: the blocked-step message also names Hold. The feed page's pending answer has `pending_holds`; no "!" is raised for it
  (nothing on the page can act on it). `apps/consumer-ui` changed (the product page lists held columns).
- T6: `core/repositories/standard_records.py` gains `flagged_value_counts()`.

## Questions as asked

### Q1. T5 rests on things the repository does not have

- The seven demo workbooks are in `Claude outputs/amaze-demo-data.zip`, with their generator `make_demo_data.py` inside the zip.
  `Claude outputs/` is gitignored, so neither the workbooks nor `Amaze-demo-script-v3.md` can be committed. An identical copy of
  the zip is in the Downloads folder.
- No test pins the trust scores 99.2 / 88.6 / 98.8 / 86.6. The zip's README gives them as expected outcomes; the demo script says
  they are arithmetic on the planted rows. (Searched `tests/`, `e2e/`, `apps/`, `core/`, `scripts/` for the four numbers.)
- A pytest that onboards `SYN_Bond_Reference_v1` cannot read an ignored file on another machine or on Replit.

Options:

- **A (recommended).** Move the generator into the repository (`scripts/make_demo_data.py`). Tests generate the workbooks into
  `tmp_path`. First write a new test that pins the four scores and see it pass on the unchanged generator; then add `ABC` and run
  that test unchanged. Then rewrite the local zip and edit the local demo script. This adds a tracked generator and a new test.
- **B.** Edit the zip and the demo script locally only. The ABC test skips when the zip is absent; the four scores are checked by
  a one-off run, not by a kept test.
- **C.** Drop T5 from this phase.

### Q2. When can a held column be ignored or requested "later"?

`POST /onboardings/{id}/cannot-map` works only while the onboarding is on the mapping step. After go-live there is no way to Ignore
a column, so the feed page's to-do could not be completed there.

- **A (recommended).** Within the onboarding only: on the mapping step, including after going back to it. After the onboarding is
  done, the to-do is listed but the feed page gets no new buttons; a UI polish item records that.
- **B.** Also Ignore and Request from the feed page after go-live. This needs a new write endpoint and new feed page controls.

## Assumptions (do not change scope; correct any that is wrong)

1. T1: "Onboard" replaces the step label and UploadView's title ("Onboard a file") and button. "Upload a new file" on the first
   load step and the role message keep their words.
2. T2: also the schedule summary line in `core/domain/schedule.py` ("60 min wait period"), the field label
   "Wait period (minutes)", the stories' expected text and `docs/demo.md`. Code comments, names and test ids keep "grace".
   Alerts already written keep their old text.
3. T3: "latest stored file" is the feed's latest fetched file, as `rule_rows` reads it; a file waiting in the drop folder and not
   yet loaded is not read.
4. T3: "other mapped columns" are the current mappings plus the pending mapping proposals (during onboarding nothing is approved
   yet). Any backend role may read the endpoint, as for rule rows. `n` is cut to the row count.
5. T4: `hold` is an onboarding event (`column_held`), so migration `0046` re-creates `ck_onboarding_events_event` only. No
   proposal and no model call.
6. T4: "stewards told once" means one notice per feed and column to the `data_steward` role, never repeated by going back and
   holding again.
7. T4: a held column is a third list, "on hold", in `columns_not_loaded()`; it is in neither "ignored" nor "waiting for glossary".
8. T6: for a rule with element columns the distribution is of the first one; `?column=` picks another. An own-SQL rule with no
   element column and no `?column=` has no distribution. Empty values are one value, shown as "(empty)". Waived rows are not
   counted as failing.

## Tasks

| Task | Change | Tests first |
|---|---|---|
| T1 | `apps/ui-shared/Stepper.tsx`, `UploadView.tsx`; matching text in `e2e/` | vitest: step label, title, button |
| T2 | `ScheduleForm.tsx`, `DeliveriesTab.tsx`, `DeliveriesRanking`, `core/domain/schedule.py`, `core/steps/deliveries.py` | vitest: label and schedule line; pytest: alert body |
| T3 | new read-only step and `GET /api/amaze/feeds/{id}/mapping-samples`; mapping panel and feed page mapping list | pytest: seeded `random.Random`, n over the row count, `no_file`, `column_not_found`; vitest: "row N of M" |
| T4 | `hold` on the cannot-map endpoint; `cannot_map.py`; pending answer and not-loaded lists; migration `0046` | pytest: mapping completes, go-live not blocked, one notice, Request and Ignore from hold; vitest: button and state text |
| T5 | waits for Q1 | waits for Q1 |
| T6 | `core/steps/rule_rows.py`, its router, the rows panel | pytest: both sources and tie order; vitest: table |

## Finish

`pytest -q -n 6`; `npm --prefix apps\backend-ui test`; the PoC story with `REQUIRE_FOUR_EYES=true`, the operator story and the
screens run, each summary line pasted. Append UI polish items to `docs/ui-polish.md`. Do not merge or push.
