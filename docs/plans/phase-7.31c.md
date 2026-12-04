# Phase 7.31c: unmapped columns are handled at Glossary requests

All work on a column with no glossary match happens in the onboarding's Glossary requests step: the choice, the element
draft's approval and the column's mapping approval. Mapping shows and decides only the columns that matched. Branch
`phase-7.31c` from `main` `5086003`. **No model call is added and no migration.**

## Assumptions (what the prompt leaves open; none changes scope)

1. **A Request made on the Glossary requests step runs the step's own job again** (job queued, state `agent_working`, no new
   `entered` event), so the draft arrives as an item of the step with the usual confidence and pre-acceptance, the screen already
   polls, and items decided before stay listed. The route wakes the onboarding worker, not the glossary worker. The screen shows
   "working" for that moment. A busy builder gives the step's existing failure and "Try again".
2. A Request made on Mapping (a person who went back, API only: the UI no longer offers it) behaves as today.
3. Events keep their names; a choice made on the Glossary requests step is recorded as before (`glossary_requested`,
   `column_held` under step `mapping`; the Ignore proposal's `item_added` under the step it was made on).
4. **Ignore on this step** is the same excluded manual mapping, approved with the step's Approve & next like any item.
5. **The mapping card appears however the element was approved**, also from the main Glossary page: the step lists the manual
   mapping proposals of requested columns, not only the ones an event added. The main Glossary page does not change.
6. `edit_item()` and `reject_item()` accept any item the current step lists, so a mapping can be edited on this step.
7. Mapping's line counts every cannot-map column, decided or not. It is left out when there are none.
8. "A column the glossary owner rejected goes back to undecided, as today": as today it can then be ignored or held, not
   requested again. A request that produced no draft also stays as today.
9. Back to Mapping and forward again rejects pending drafts by `system`, as today.
10. The PoC story and the screens run's PoC path use the feed page workbench, not the onboarding, so they should not need a
    change. The operator story, the workspace shots and the demo story do (`e2e/operator_flow.ts`, `demo_story.spec.ts`).
11. `Claude outputs/` is git-ignored, so the demo script edit is local and not in the commit.

## Tasks (test first for each)

- **T1** `core/steps/onboarding.py`: `_undecided_columns()` checks step `glossary`. `MappingPanel.tsx`: one line, no list.
- **T2** `decide_cannot_map()` accepts `mapping` or `glossary`; on `glossary` a Request queues the step's job.
  `apps/api/routers/onboarding.py`: wake the matching worker. `GlossaryPanel.tsx` shows `CannotMapList`.
- **T3** `_step_items()` lists the requested columns' mapping proposals on `glossary`; `_item_step()` takes any listed item.
  `GlossaryPanel.tsx`: per column the choice row, then the element card, then the mapping card.
- **T4** `e2e/operator_flow.ts`, `e2e/tests/demo_story.spec.ts`, the local demo script, CLAUDE.md, `docs/ui-polish.md`.

## Checks

`pytest -q -n 6`; `npm --prefix apps\backend-ui test`; Playwright: PoC story (`REQUIRE_FOUR_EYES=true`), operator story, demo
story, screens run; `tests/test_demo_data_scores.py` unchanged.
