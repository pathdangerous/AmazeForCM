# Phase 7.23: dependency on existing data (impact of a change, and "does this data already exist?")

Owner ask: "dependency on existing data", mainly the **impact when a feed changes**, and also whether the data already exists
before onboarding. Branch `phase-7.23` from `main` (55766b7). Next migration: **0041** (one new append-only table and one widened CHECK; section 4 and assumption 19).

Rules unchanged: rule 1 (a person decides every proposal), rule 2 (no model call in the run engine or entitlement), rule 3
(typed negative outcomes), rule 4 (a model call is logged: **this phase calls no model**; impact and overlap are computed by
code from the tables), rule 7 (configuration is versioned). **No guard is loosened or worked around**: the impact panel's tick
is a UI gate only; the approval rules do not change.

## 1. Assumptions (numbered; none changes scope, three are decisions for the owner, marked **Ask**)

1. **A consumer** of a feed is (a) the requester of a requirement whose current choice selects the feed and whose status is one
   of `CONSUMER_STATUSES` (the definition `consumers_of()` in step 12 already uses), and (b) a *user* with a current grant on the
   feed's product (a `product_grants` replay: the latest event of the subject is `grant`). The **product owner** is listed apart
   as `owner` and is not counted among the consumers (the owner is the person making the change). Role grants are shown as
   role names in the dependency graph; the people holding a role are **not** enumerated or notified. *Ask: Q1.*
2. A feed has at most one product (migration 0019), so "per affected product" is one product per feed, but an **element** change
   reaches one product per feed that maps the element. The code returns a list either way.
3. "Columns a consumer has" are the elements the product holds **and** the feed's current mappings still name (the same rule
   `product_page` uses). The source column an element comes from is the current mapping's `source_field`. Columns are compared
   in any case, as step 12 does.
4. **Severity** (code, no model): `breaking` = a column consumers have disappears or changes type, or the data goes away;
   `changed` = a column's meaning or the data's refresh changes; `informational` = nothing a consumer has changes. The table is
   in section 3 and every row has a test.
5. **Impact is advisory.** `impact_of()` reads and writes nothing. The panel's tick "I have seen the impact" gates the approve
   button in the browser only; the endpoints accept the same approval without it (same as today). No approval rule changes.
6. **No impact is a typed answer**: `no_impact` (with the reason: no product yet, no consumer-visible column, nothing differs),
   `impact_target_not_found` (an unknown feed, element, proposal or change). A feed with a product and **no consumer** is still
   `impact_found` with `consumers.count = 0` (the product's columns are affected whoever reads them).
7. **The impact of a pending change is computed before the decision** (the old mapping, the previous go-live and the current
   element version are still there) and written with the decision in the same transaction. `decide_proposal()` is the one place
   every proposal decision passes (the workbench and the onboarding item decision), so the hook is there; the glossary upload
   decision, the schedule change, pause and resume have their own hooks. Only an **approval** notifies; a rejection never does.
8. **Notices (T4).** One in-app notice per change per consumer, written only for severity `changed` or `breaking` (an
   `informational` change is recorded and shown in the panel, but nobody is paged). It names the product and the columns:
   "BEST_DPS in Bloomberg security master changed type". The link is `#/product/<code>`. "Once": a change has a **change key**
   (section 4) and `impact_records.change_key` is unique, so the second attempt (a reload, a rerun, a retry) finds the record and
   writes no notice. A consumer with two roles in one change is one person: one notice.
9. **Held load and missing delivery** already tell people. The held-load notice to the owner, operations and the backend team
   is **unchanged**; a consumer (requester or grantee) now gets the product's notice ("Bloomberg security master was not
   refreshed today", with the columns) **instead of** "Load held: <feed code>", so no one is told twice. The existing test
   that expects the old subject for a requester is updated: a recorded deviation. A missing delivery tells the owner as today
   and now also the consumers, once (the `delivery_alerts` row is the once; the change key repeats it). A **late** delivery is
   informational: recorded in the panel, no notice. *Ask: Q2.*
10. **Feed deleted** keeps its existing notice (`delete_feed()` already tells the requesters, the product's owner and the
    grantees "Feed deleted: <code>"); this phase adds the panel before the delete and a record, not a second notice.
11. **Pause** is `changed` (the product keeps its last release but stops refreshing); resume is not a change with impact.
12. **Schedule change** is `informational`, except a change **to one-time** from recurring, which is `changed` (it will no longer
    refresh). The panel shows it; a notice goes only for `changed`.
13. **A new code version (go-live 2 and later)** is compared with the previous go-live's pinned configuration: a mapping
    (source field, element) the new configuration no longer has is `breaking` for that element; a new one is `informational`;
    different rules or transformations are `changed`; an identical configuration is `no_impact`. The first go-live is
    `no_impact` (no product yet, nobody consumes it).
14. **An element version change** (7.19 glossary update): `data_type` differs is `breaking` for every product column built on it;
    `definition` or `unit` is `changed`; `name`, `domain` or `aliases` is `informational`. The impact is computed from the
    `glossary_import` proposal's payload against the element's current version, never from what the browser says.
15. **Reports and patterns that mention a feed** (T1): reports are the stored `reports` rows whose `numbers.feeds` names the
    feed's code (the latest 10, newest first); patterns are the recurring failure patterns of the feed read by the existing
    `analyse_failures()` (read only). Neither is notified.
16. **No new library** for the lineage view (T5): SVG and CSS in the existing look (Mantine theme, fills with words, never colour
    alone). Both UI suites keep `src/theme.ts` byte-identical.
17. **Overlap (T6)** is the share of the uploaded file's columns that an existing feed already maps: a column counts when
    `candidates.py` ranks an element for it **and** that feed's current mapping names that element (so it is "already loaded",
    not just "similar"). Only feeds with at least one column in common are listed, at most 3 shown, best first. A file whose
    SHA-256 equals a stored file of another feed (a load's arrival hash, or a fetch's) is flagged `same_file`. It **never blocks**:
    both choices are always offered. The choice is written to the onboarding timeline (an existing event kind or a new one: see
    assumption 19).
18. **Dev ports** 8000, 5173 and 5174 were free when the phase began (checked); the Playwright stories start their own on other
    ports. If one is busy when a story runs, stop and ask.
19. **The overlap choice is written when the feed is created.** Before "Create the feed" there is no onboarding session, so
    the confirm request carries the choice and writes an `overlap_choice` event on the new session's timeline. No existing
    event name fits, so migration 0041 also widens `ck_onboarding_events_event` by that one name (precedent: 0040). Adding an
    allowed value is not loosening a guard: no trigger, no append-only rule and no `amaze_delete_feed()` text changes. "Open
    the existing product" creates nothing, so it has no timeline to be written to. If this touches more than the CHECK, STOP
    and ask.

**Ask: Q1** (assumption 1: the product owner and role holders are not "consumers"), **Q2** (assumption 9: a consumer's held-load
notice replaces "Load held"). I proceed on the stated defaults; a different answer changes one function each.

## 2. What exists today (read from the code)

- `products` (one per feed, 0019), `product_elements` (append-only), `product_grants` (append-only events with `seq`),
  `mappings` (versioned per feed and source field), `feed_go_lives` (pins `mapping_ids`, `rule_ids`, `transformation_ids`),
  `feed_schedules`, `feed_status_events` (pause, resume), `loads` (status, arrival detail with the drift report),
  `delivery_alerts`, `reports` (JSONB numbers), `notifications` (in-app, no key column).
- `core/steps/s12_arrival.consumers_of()` (requesters + owner), `core/steps/product_columns.gain_elements()` (7.19: the only
  notice that names a product column today), `core/steps/drift.py` (the drift report and its actions),
  `core/steps/s15_certify.py` (held-load notices), `core/steps/deliveries.record_missing_alerts()` (owner only),
  `core/steps/feed_lifecycle.py` (pause, resume, delete), `core/steps/glossary_upload.py` (the update row),
  `core/steps/candidates.py` and `matching.py` (name, alias and type scoring; no model).
- The UI approval points: the feed page's Drift section, the Mapping step (onboarding) and the feed page's Mapping section,
  the glossary upload rows, "Change schedule", the Go-live step and the feed page's Go live section, and Pause / Delete.
- **There is no record of a change and its impact.** A notice cannot say which change it belongs to, and "recent changes with
  who approved them" does not exist as data. That is why section 4 adds one table.

## 3. Impact rules (T2), one row, one test each

| Change | Product column(s) | Severity |
|---|---|---|
| `column_added` (a new source column) | none yet | informational |
| `column_removed` mapped, element in the product | that element | **breaking** |
| `column_removed` not mapped or not in the product | none | informational |
| `column_type_changed` mapped, in the product | that element | **breaking** |
| `column_type_changed` not mapped | none | informational |
| `column_ignored` mapped, in the product | that element | **breaking** |
| `column_ignored` not mapped | none | informational |
| `column_waiting_for_glossary` | none (not loaded yet) | informational |
| `mapping_changed` to another element, old one in the product | the old element (leaves), the new (joins) | **breaking** |
| `mapping_changed` from nothing | the new element | informational |
| `element_version_changed` data_type | each product column on it | **breaking** |
| `element_version_changed` definition or unit | each product column on it | changed |
| `element_version_changed` name, domain, aliases | each product column on it | informational |
| `new_code_version` a mapping removed | that element | **breaking** |
| `new_code_version` rules or transformations differ | none | changed |
| `new_code_version` a mapping added | that element | informational |
| `schedule_changed` to one-time | all | changed |
| `schedule_changed` other | none | informational |
| `feed_paused` | all | changed |
| `feed_deleted` | all | **breaking** |
| `load_held` | all | changed |
| `delivery_missing` | all | changed |
| `delivery_late` | none | informational |

A product's severity is the highest of its columns' and the change's own; the report's severity is the highest of its items.

## 4. Data: migration 0041, `impact_records` (one append-only table)

`impact_records`: `id`, `created_at`, `change_key` (unique, text: `<kind>:<proposal id | load id | feed:due time | schedule
version | event id>`), `kind`, `feed_id` (a plain uuid, **no foreign key**: the record outlives the feed, like
`profile_erasures`), `feed_code`, `product_code` (nullable), `severity` (`breaking|changed|informational`), `approved_by`
(a person, or `system` for a load held or a delivery missing), `summary` (text), `detail` (JSONB: the items, the consumers'
ids at that time, the columns). Checks: severity and kind lists, `summary` present, `approved_by` present, `detail` an object.
Append-only (UPDATE, DELETE, TRUNCATE refused, no delete exception: it is not deleted with its feed). No trigger of any other
table changes; `amaze_delete_feed()` is untouched. Downgrade stops while a row exists. PostgreSQL 14 features only. This table
is what T4 uses for "once" and what T5 reads for "recent changes".

## 5. Tasks (one commit each)

- **T0** this plan and the `BUILD_PLAN.md` entry.
- **T1** `core/steps/impact.py`, read only: `feed_dependencies()` and `element_dependencies()`, typed outcomes
  `dependencies_found`, `dependency_target_not_found`; `GET /api/amaze/feeds/{id}/dependencies` and
  `GET /api/amaze/glossary/elements/{key}/dependencies`.
- **T2** `impact_of()` (all change kinds, section 3), typed `impact_found | no_impact | impact_target_not_found`;
  `POST /api/amaze/impact` (read only, nothing written, no model).
- **T3** the Impact panel (backend-ui) above the approve button at: drift actions, a mapping approval or ignore on a feed with
  a product, a glossary import "update" row, Change schedule, Approve go-live (version 2 and later), Pause and Delete. A
  breaking impact needs the tick.
- **T4** migration 0041 and `impact_records`; the notices (approval, held load, missing delivery); consumer-ui shows them in
  the existing bell (no change needed beyond the link).
- **T5** Impact tab on the feed page (lineage in SVG/CSS, recent changes from `impact_records`); on the Glossary page each
  element shows "used by N feeds, M product columns" with a link to the list.
- **T6** upload overlap: `core/steps/overlap.py`, the panel on the upload screen, the choice in the onboarding timeline.
- **T7** demo story and `docs/demo.md`, `docs/ui-polish.md`, graphify, the full run, push.

## 6. Tests (named per task; each new test's failing summary line is pasted in its commit report before its code)

T1 dependency graph for a feed and an element. T2 each change kind and its severity, one test per row of section 3. T3 the
panel shows at each approval point, and the breaking tick is required in the UI. T4 notices once per change per consumer;
held and missing notices; a rejection writes nothing; a second approval attempt writes nothing; **commit-visibility** (one
happy-path test per committing endpoint or job that now writes a notice or a record, with the test time added stated).
T5 lineage data. T6 overlap percentage and same-file detection. Phase-wide: `proposal_log` is unchanged by every one of them
(no model call).

## 7. Out of scope (deferred)

- Notifying the people who hold a granted role; notifying the product owner of a consumer-side change.
- Impact on reports and patterns (they are listed as dependents, never notified).
- A history of impact before 7.23 (no record exists; the tab starts empty and fills from the first approval).
- Taking back a notice; a digest instead of one notice per change; email (the Notifier port's email adapter is a stub).
- Blocking an approval on a breaking impact (the owner asked for a panel and a tick, not a rule).

## 8. Outcome

Built as planned (T0 to T7), migration 0041 only (`impact_records`, one widened CHECK); no guard loosened, `amaze_delete_feed()` untouched.
Differences from the plan:

- Assumption 9 held: a consumer of a held load is told by the product's name instead of "Load held" (the certification's `warned`
  now also names grant holders). A first load that is held has no product, so it behaves as before.
- `tests/test_feed_delete.py` lists `impact_records` with the records that outlive their feed (a test list, not a guard).
- The Impact panel shows only where a feed has a product to affect; in the onboarding (no product yet) it is not shown. Several
  existing UI tests now wait for the panel's read before pressing an approve button (the gate is closed while it reads).
- "Open the existing product" opens the feed page (the marketplace is another app).
- The demo story makes Riley a consumer with one grant (`e2e/demo_consumer.py`); the story's second glossary approval (BEST_ROE,
  already a product column) now needs the tick, which is the panel doing its job.
- Order deviations (tests after code on first run): T2 (`impact_of.py`, checked by three mutations afterwards), T5 backend and T6 core.
- Results: `pytest -q -n 6` 4137 passed, 4 skipped; backend-ui 51 files, 393 tests; consumer-ui 10 files, 36 tests; the PoC, operator and
  demo stories pass.
