# Amaze for CM PoC — Build plan

One end-to-end path, built in phases. Each phase ends with something that runs and a test that proves it. Do not start a phase until the previous one passes.

**The PoC story:** a consumer asks for data that does not exist yet. The custom data product finds sources; the requester picks one and sees "being onboarded". The file is profiled with SQL before registration and the backend team signs it off. The glossary builder proposes elements in the background and a person approves them. The load runs on approved SQL rules, is certified and released, and the requester is told it is ready. A later delivery with a changed structure is held and a person is notified.

## Phase 0 — Skeleton and placeholders

- Repository layout as in `CLAUDE.md`. No Docker.
- `scripts/setup_db.ps1` creates the `amaze` database and user in the local PostgreSQL; Alembic runs the first migration.
- Python virtual environment for the API; `npm` projects for both UIs; `scripts/dev.ps1` starts the API and both UIs.
- All ports in `ports/` (renamed from `platform/`, which hides Python's built-in module) with local adapters working and Azure adapters as stubs (signatures, config keys, `NotImplementedError`).
- `LLM_PROVIDER=mock` by default; `MockProvider` returns schema-valid outputs from fixtures.
- `ProposalLog` table and `record()`; seeded dev users for each role.
- Import-boundary test: `core/engine` and `core/entitlement` cannot import `agents` or `ports.llm`.
- **Done when:** `scripts/dev.ps1` starts the API and both UIs, both UIs load in the browser, and tests pass.

## Phase 1 — Domain, repositories and glossary

- Models and tables: Requirement, Feed (candidate and registered), GlossaryElement, Mapping (level 1), Rule, Load, Product, Proposal, Approval, Notification.
- Seed a small synthetic enterprise glossary (security master and pricing elements).
- Feed registry and glossary views in `backend-ui`.
- **Done when:** a person can browse the glossary and the empty feed registry.

## Phase 2 — Consumption request and routing (17, routing checks, 01)

- `consumer-ui`: search (step 17), with "not entitled, shown with route to access".
- Routing checks in order: product exists → reuse; compose (stub); data in domains → create; else raise requirement (step 01).
- Requester status page showing the request's state.
- **Done when:** a search for missing data raises a requirement and the requester sees its status.

## Phase 3 — Custom data product ingestion (S1–S4)

Built in two parts (phase 3 plan): **3a** without agents (Known source?, S4 fetch, the daily job, connectors) and **3b** with them (S1–S3, the agent base, the DiscoveryAssistant). The requester's acceptance of a source's stated conditions is the only approval of a source; the backend team reviews the data in phase 4.

- IntentAgent and SourceDiscoveryAgent (mock) list candidate sources from `fixtures/sources/`, with licence and approvals needed.
- Requester picks a source in `consumer-ui`; sees "Your data is getting onboarded; we will notify you once it is ready."
- Local HTTP or file connector fetches a sample; local scheduler registers a daily job (Azure Functions stub in place).
- Negative outcomes: `no_fit`, `approval_missing`, `source_down`.
- The agent base class logs every proposal itself: `agents/base.Agent.run()` is the only public entry point; it calls the `LLMProvider`, then `ProposalLog.record()`, then creates the proposal rows linked to that log row. A subclass cannot replace `run()`. Tests prove a subclass defining `run()` is refused when the class is created, and that every proposal points at its `proposal_log` row (phase 1 plan, section 18).
- `HttpConnector` closes its connections: it gets `close()` and works in a `with` block; a test asserts the connection is closed after a fetch, including a failed one.
- Local scheduler jobs are kept in memory today: store them in PostgreSQL or re-register them from the database at start-up (phase 0 plan, risk 1).
- DiscoveryAssistant (step 17): search by element, domain or purpose, on `agents/base.Agent.run()`, beside phase 2's deterministic search (moved from phase 2; phase 2 plan, section 17).
- A selected source that stays down is released, by the requester or after `SOURCE_DOWN_RELEASE_DAYS` failed days in a row, and the requester picks again; every choice and release is a versioned `source_choices` row. The daily job fetches registered feeds always, and candidate feeds only while a requirement selects them (phase 3 plan, assumptions 49 to 55).
- **Done when:** picking a source produces a fetched file handed to step 02.

## Phase 4 — Profile, sign-off, register (02–04)

- DuckDB profiles the file directly: columns, types, null rates, distinct counts, coverage against the requirement. It reads the file only through `BlobStore.get()`, in memory, with no database connection held. A file with no data rows is `spec_only_low_confidence`.
- ProfilerAgent (mock) summarises; backend team signs off: `meets`, `meets_with_gaps`, `rejected`. The sign-off is the backend team's decision on the summary: approved when the person keeps the recommended outcome, rejected when they choose another. `meets` is refused on a spec-only profile.
- A rejection is final in the PoC: the feed is rejected, every requirement that selects it is released (`candidate_rejected`) and its requester is told the reasons; the source is not offered again.
- Register with owner (a data owner), licence (permitted use, redistribution, copied from the catalogue) and who may see it (open or restricted). A requirement handed to a source whose feed is already registered is `duplicate_linked`: by source code, with nothing fetched or registered again.
- **Done when:** a rejected candidate keeps its reasons and the requester is told; an accepted one is registered.

## Phase 5 — Glossary builder and mapping (05–06)

- GlossaryBuilderAgent runs in the background on new columns only; progress banner in `backend-ui`; glossary owner approves.
- MappingAgent proposes source → standard model mappings; steward approves; ties go to the steward.
- Gold mappings in `fixtures/gold/` and an evaluation script that scores any `LLMProvider` against them (needed when Azure OpenAI replaces the mock).
- **Done when:** approved mappings are stored as a versioned configuration.
- As built (phase 5 plan, `docs/plans/phase-5.md`): registering a feed queues one `glossary_runs` row (one active run per feed), committed with the registration; the worker claims it with a lease (`GLOSSARY_RUN_LEASE_SECONDS`), calls the builder with no connection held and records one proposal per new column (`proposed`, `duplicate_alias` as an alias proposal, or `conflict_to_owner`). Both agents see at most 10 candidate elements per column, never the whole glossary; the DiscoveryAssistant too. Step 06 runs in the steward's request; a column with no element goes back to step 05 as a `sent_back` run. Migration `0016` makes `mappings` and non-seed `glossary_elements` match their approved proposal, allows one pending proposal per feed column, and guards the run table. `python -m agents.evaluate_mappings` logs to `amaze_eval` (`EVAL_DATABASE_URL`); the mock scores 25 of 31.

## Phase 6 — Rules, approval and the run engine (09, 11, 13)

- RuleRecommenderAgent proposes SQL rules; back-test on fixture history; steward approves, then checker.
- ReviewSummariserAgent drafts the go-live summary; data owner approves; job scheduled; hypercare flag set.
- Run engine: raw → curated → validated → standard model, each stage tracked; failed file rolled back. No AI.
- Mastering and transformations: minimal pass-through in the PoC, clearly marked.
- **Done when:** an approved feed loads end to end from configuration alone.
- **As built (phase 6, `docs/plans/phase-6.md`):** migration `0018` (go-lives, load stages, standard records, rule
  and load guards G1 to G11); `core/engine/` (sandbox, curate, pass-through, run); steps 09 and 11
  (`s09_rules.py`, `s11_go_live.py`); the daily job loads a feed after its fetch once it has a go-live, and
  operations' Load now; backend-ui Rules, Go-live and Loads sections. The done-when test is
  `test_api_amaze_go_live.py::test_done_when_an_approved_feed_loads_end_to_end_from_configuration_alone`.

## Phase 7 — Every load and release (12, 15) and the consumer loop closing

- Step 12: arrival check and deterministic structure check against the template: `additive_parked`, `breaking_held`, both notify.
- Step 15: certification with a simple trust score; `released` or `held_consumers_warned`.
- On release, the product is created (step 20) and the requester gets "Ready" (or "Access restricted").
- **Done when:** the Playwright test runs the full PoC story, including one held delivery.
- **As built (phase 7, `docs/plans/phase-7.md`):** migration `0019` (arrival fields and the `quarantined` and
  `abandoned` statuses on loads, `load_certifications`, `products.feed_id`, the `structure_change` glossary run
  reason; guards G12 to G16); steps 12, 15 and 20 (`s12_arrival.py`, `s15_certify.py`, `s20_create_product.py`),
  run in one finishing transaction after the engine; the stale clear; the daily job and Load now run 12, 13, 15
  and 20; the back-test also reads the feed's own loads; requester states up to "Ready"; `GET /api/notifications`
  and a Notifications tab in both UIs; parallel test runs (`pytest -q -n 6`, a schema per worker). The done-when
  test is `e2e/tests/poc_story.spec.ts`, on `amaze_test` schema `e2e_story`.

## Phase 7.5 — UI polish

- Work through `docs/ui-polish.md`.
- First decide on a component library and the visual reference; then apply them to both UIs.
- **Done when:** the Playwright test still passes and the screenshots are approved.
- **As built (phase 7.5, `docs/plans/phase-7.5.md`):** Mantine 9.7.4 and one `src/theme.ts` (the Hexaware
  palette, derived dark values, every text/background pair at 4.5:1; byte-identical in both apps, checked by
  `tests/test_ui_shared_look.py`); both UIs converted; component checks (`npm test`, vitest) in both apps; the
  screens harness (`e2e/playwright.screens.config.ts`) and the before and after shots in
  `docs/phase75-screenshots/`. Read fields only, no migration: `GET /api/amaze/people`, `source_name`,
  `raised_at`, `coverage_titles`, `element_names`, the builder's own rule for `why_none`; notification links at
  five sites. Each polish line's fate is in `docs/ui-polish.md`.

## Phase 7.9 — Feed lifecycle

- Existing scope and results: `docs/plans/phase-7.9.md`.

## Phase 7.10 — One entrance, two personas

- Owner-approved scope: reproducible Replit setup, one preview entrance, Marketplace under `/market/`,
  and shared development persona selection. Plan: `docs/plans/phase-7.10.md`.
- **Done when:** fresh runtime setup, both B10 stories, both UI suites and the full Python suite pass;
  both apps work through port 5000 and locally. Push the phase branch; do not merge.

## Phase 7.11 — UI redesign

- Owner-approved references: `docs/design/phase-7.11/`; implementation plan:
  `docs/plans/phase-7.11.md`.
- Match the supplied tokens and mockups with Mantine and shared components.
  Operations overview uses real data only; existing behavior and test IDs stay intact.
- **Done when:** both UI suites, full Python suite, both B10 stories, contrast and
  keyboard checks pass; screens are written to `docs/phase75-screenshots/phase711/`.
  Push `phase-7.11`; do not merge.

## Phase 7.12 — Business-user profile, completion report, versioned code, drift, manual items

Plan: `docs/plans/phase-7.12.md`. Tasks: T0 decisions, T1 profile for business users and agent actions, T2 completion
report, T3 generated code (migration 0029), T4 drift on a new delivery, T5 overview, T6 demo and roadmap, T7 manual items.

Decisions (T0):
- Agents draft code; a person approves it; only approved code runs, and it runs with no model (rule 2).
- Exception fixes: agents propose, a person approves in bulk; an agent never changes data alone (rule 1).
- Erasing profiling history is a recorded erase, like 7.9's feed delete (rule 7): never an edit in place.
- The demo covers T1-T4 and T7; whatever is not built goes on the roadmap (T6).
- **Done when:** `pytest -q -n 6`, both UI suites and all Playwright stories pass. Push `phase-7.12`; do not merge.

## Phase 7.13 — Run all agents ahead, review the chain once

Plan: `docs/plans/phase-7.13.md`. One click on the onboarding ("Run all agents", session `run_mode = chain`) makes the
worker run glossary, mapping, transformations and rules in turn on **draft** upstream proposals; a person reviews the
whole chain once and approves top to bottom. Tasks: T0 design (stop for review), T1 chain worker and drafts
(migration 0032; T1a, T1b, T1c), T2 chain review screen, T3 approval order and stale reruns, T4 the system-rejection
defect (Back), T5 demo (`docs/demo.md`) and finish.

Decisions (T0, approved 2026-11-24):
- Rule 1 unchanged: every item is approved by a person, one approval row per item; "Approve all confident" loops the
  existing per-item decisions. Nothing is written to `mappings`, `rules` or `transformations` before its approval.
- A draft records the drafts it used (`proposal_bases`); "stale" is derived (an upstream draft was edited, rejected or
  is itself stale), never stored. An edit or rejection re-runs only the agents of the stale drafts.
- The database refuses the approval of a draft whose upstream drafts are not approved.
- The profile approval stays the one click that registers the feed; the chain runs after it. Go-live and steps 12-15
  are unchanged.
- **Done when:** `pytest -q -n 6`, both UI suites and all Playwright stories pass. Push `phase-7.13`; do not merge.

## Phase 7.14 — Exceptions, agent-proposed fixes, bulk approval, rerun

Plan: `docs/plans/phase-7.14.md`. Tasks: T0 design (stop for answers), T1 exceptions view per load and feed (migration
0033: the value-pattern function), T2 ExceptionFixAgent and resolutions (migration 0034), T3 bulk approve and rerun of a
held load, T4 owner notifications and Overview counts (by agent / by hand).

Decisions (T0, answered 2026-11-24): a load rerun after a transformation fix waits for the owner's go-live; waivers are
not pinned by the go-live, are approved by the steward and then the data owner named at registration, count as unflagged
and are shown separately in the certification; a rerun is `purpose = 'scheduled'` + `rerun_of_load_id` + reason; fixes
are transformation, waive and refer. Exception fixes are kept out of 7.13's `draft_config()` and have no bases.

- Exception = one flagged row and rule; group = rule + value pattern. An agent proposes one fix per group (transformation,
  waive with reason, refer to provider); a person approves in bulk; an agent never changes data (rule 1); records stay
  append-only (a waiver is read by the engine at the rerun, never written into an old record).
- A rerun is a new, recorded scheduled load of the held load's file (`rerun_of_load_id`, reason); step 12 skips the
  resend check against that one load only.
- Out of scope: owner reports and recurring-failure patterns (7.15).
- **Done when:** `pytest -q -n 6`, both UI suites and all Playwright stories pass; `docs/demo.md` covers 7.14.
  Push `phase-7.14`; do not merge.

## Phase 7.15 — Reports, recurring patterns, audit view

Plan: `docs/plans/phase-7.15.md`. Tasks: T0 plan, T1 recurring failure patterns (code only, no model), T2 a report per data
owner and per data steward (numbers from code; `ReportSummariserAgent`, A1, may write the narrative), T3 daily and monthly
report jobs (in-app notices; email stays a stub), T4 the audit view with a CSV export.

- A pattern is the same rule failing on the same weekday, day of month or provider date across at least N loads (a
  setting), with the dates as evidence; groups referred to the provider in 7.14 are listed once.
- A report is append-only and versioned (migration 0035); its numbers are counted by code from the tables and hashed by the
  database; the narrative is a separate field, logged like every model call, and can never change a number (a number the
  narrative states that the report does not hold refuses the narrative, not the report).
- Out of scope: sending email, and the erase of profiling history (7.16).
- **Done when:** `pytest -q -n 6`, both UI suites and all Playwright stories pass; `docs/demo.md` covers 7.15.
  Push `phase-7.15`; do not merge.

## Phase 7.16 — Demo data for the reports; recorded erase of profiling history

Plan: `docs/plans/phase-7.16.md`. Tasks: plan, T0a "Preview today so far" on the Reports screen (numbers only, never
stored), T0b `python -m core.seed --demo-history` (21 days through the real daily pipeline with an injected clock, one
weekday pattern), T1 `amaze_erase_profiles(feed, before, reason, by)` (migration 0036: the only delete path of a profile;
keeps the latest profile and any profile a registration, glossary run, arrival, code version or report points to; writes
append-only `profile_erasures`), T2 the History panel (select, reason, confirm; "erased by X") and the audit view's rows.

- Exception to rules 1/7, like 7.9's: a profile is a measurement of a file, not configuration; only the function deletes it,
  and the record outlives it.
- Out of scope: erasing anything but profiles, erasing the latest profile, email.
- **Done when:** `pytest -q -n 6`, both UI suites and all Playwright stories pass; `docs/demo.md` covers 7.16.
  Push `phase-7.16`; do not merge.

## Phase 7.17 — Code pipeline: commit, checks, test load, result; go-live needs a pass

Plan: `docs/plans/phase-7.17.md`. Tasks: plan, T1 port `Pipeline` (`ports/pipeline`, `PIPELINE_PROVIDER=local|azure_devops`;
local = a separate git repository under `PIPELINE_REPO_ROOT`, one folder per feed, one commit per code version; Azure DevOps
a stub), T2 `pipeline_runs` (migration 0037, append-only) with the stages commit, SQL parse, sandbox rule check, test load
and a typed result, and a go-live that needs a passed run of the code version it pins, T3 the Code view (runs, stages, logs,
commit hash, "Run pipeline") and the endpoints.

- Code is generated from approved configuration (7.12); the pipeline only checks and records it. No model call anywhere
  (rule 2's spirit: deterministic code); nothing is written inside this repository.
- Outcomes: `passed`, `failed_at_commit`, `failed_at_sql_parse`, `failed_at_rule_check`, `failed_at_test_load`; a go-live
  without a passed run is the named refusal `PipelineNotPassed` (409).
- Out of scope: Azure DevOps implementation, remotes and pushes, scheduled runs, a run of anything but the generated code.
- **Done when:** `pytest -q -n 6`, both UI suites and all Playwright stories pass; `docs/demo.md` covers 7.17.
  Push `phase-7.17`; do not merge. Run `alembic upgrade head` on dev and on Replit (migration 0037).

## Phase 7.18 — A seam for in-house data agents

Plan: `docs/plans/phase-7.18.md`. Tasks: plan, T1 port `ExternalAgent` (`ports/external_agents`,
`EXTERNAL_AGENT_PROVIDER=none|hexaware`; `hexaware` is a stub that raises `NotImplementedError`, `none` is never called),
T2 `Agent.run()` may route one named agent through it (`EXTERNAL_AGENT_FOR=<agent name>`, empty by default), logged by
`ProposalLog` with provider `hexaware`, a failure is the typed outcome `external_agent_unavailable` and writes nothing, T3 a
read-only Settings page in backend-ui (each agent, its provider, whether `EXTERNAL_AGENT_FOR` is set; no secret value).

- Out of scope: any network call, any real Hexaware client, changes to which agents exist. Tests use a fake adapter only.
- **Done when:** `pytest -q -n 6`, both UI suites and all Playwright stories pass; `docs/demo.md` covers 7.18.
  Push `phase-7.18`; do not merge. No migration expected (plan, assumption 9).

## Phase 7.19 — Glossary upload and Add element; a column added after the first release joins the product

Plan: `docs/plans/phase-7.19.md`. Part A (the glossary is the base for auto-mapping): T1 migration 0038 (proposal kind
`glossary_import`, no feed, approver `glossary_owner`; new versions of the glossary guards for that kind only; append-only
`glossary_uploads`), T2 upload of a CSV or XLSX (`key, name, domain, data_type, definition, aliases`), each row labelled `new |
update | unchanged | invalid(reason) | alias_conflict(element) | duplicate_in_file`, proposals only for new and update rows,
T3 Glossary page (upload, template, labelled rows with a filter, Approve/Reject selected, "Add element" = a one-row upload),
T4 the 7.15 audit view and CSV list uploads and decisions. Part B: T5 step 20 adds elements the feed's mappings gained to the
product (nothing deleted), an element no longer mapped is left out of the page, dictionary, preview and downloads, consumers get
an in-app notice.

- Rule 1: every row is a proposal a glossary owner approves. Rule 7: an approved row is a new element or a new version, never an
  edit in place. No model call (nothing is added to `proposal_log`).
- Out of scope: deleting an element, a new domain through a file, a model reading the file.
- **Done when:** `pytest -q -n 6`, both UI suites and all three Playwright stories pass; `docs/demo.md` covers 7.19.
  Push `phase-7.19`; do not merge. Run `alembic upgrade head` on dev and on Replit (migration 0038).

## Phase 7.20 — Click a rule, see its rows (green passes, red fails)

Plan: `docs/plans/phase-7.20.md`. T1 `GET /api/amaze/rules/{proposal_or_rule_id}/rows?failing_only=&page=&size=`: a rule proposal
runs its SQL in the sandbox on the feed's latest file with the draft configuration (no connection held); an approved rule reads
the newest load's `standard_records` flags (waived is its own state). Typed outcomes `rows_shown`, `rule_not_found`, `no_file`,
`sql_refused`. T2 shared `RuleRowsPanel` opened from the rule card in the Rules step, the chain review and the feed page:
affected headers marked, cells green / red / amber as fills with words, "N of M rows fail", a failing-only toggle, paging, Esc.
T3 docs.

- Rules: read only, no model call, no write, no migration.
- Out of scope: editing a rule here, a rule's history across loads, downloads.
- **Done when:** `pytest -q -n 6`, both UI suites and all three Playwright stories pass; `docs/demo.md` covers 7.20.
  Push `phase-7.20`; do not merge.

## Phase 7.21 — Recurring or one-time, and a Deliveries dashboard

Plan: `docs/plans/phase-7.21.md`. T1 append-only `feed_schedules` (migration 0039; kind one_time|recurring, frequency, weekday or
day of month, expected time, grace, timezone, notify owner; a change is a new version; checks in the database). T2 "Recurring
feed or one-time load?" on "Create the feed" (required, written with the feed), "Change schedule" on the feed page, the audit
view lists changes; a feed without one shows "Schedule not set". T3 deterministic expected vs actual (`on_time`, `late`,
`missing`, `resent_quarantined`, `held`, plus `unexpected`; typed results) and a once-per-delivery missing alert to the owner.
T4 Deliveries tab (figures, calendar, arrival vs window, rows over time), operations ranking, product page "Updated daily".
T5 demo history with one missing day and two late arrivals, `docs/demo.md`, the demo story.

- Rules: no model call; a schedule is a person's setting (versioned, who and when kept); no guard is loosened.
- Out of scope: the source's own delivery time, holidays, a schedule proposal.
- **Done when:** `pytest -q -n 6`, both UI suites and all three Playwright stories pass; `docs/demo.md` covers 7.21.
  Push `phase-7.21`; do not merge. Run `alembic upgrade head` on dev and on Replit (migration 0039).

## Phase 7.22 — Mapping before glossary; "Run all agents" removed

Plan: `docs/plans/phase-7.22.md`. Owner decisions after the demo: the 7.13 chain mode is removed; the onboarding order is
Profile, Mapping, Glossary requests, Transformations, Rules, Go-live, First load, Product ready. A column is mapped to the existing
glossary first; a column no element fits is "Cannot map: no glossary element fits" and the person chooses **Ignore** (the existing
excluded mapping) or **Request glossary element** (a builder run for that column only; the glossary owner approves; the approval
creates the column's mapping proposal). An ignored or requested column never blocks go-live and is listed by name on the
completion report, the feed page and the product page. T1 remove chain mode (per-step "Approve all confident" stays, the Back /
system-rejection fix stays, 0032's tables stay unused). T2 mapping first, cannot-map items, Ignore. T3 Request (migration 0040: two
CHECK constraints), the mapping proposal on approval, the lists. T4 element names are links with a definition card. T5 a rejected
transformation is not proposed again. T6 demo story, docs, finish.

- Rules: no model call in the run engine or entitlement; every decision is a person's; no guard is loosened or worked around.
- Out of scope: taking back a request, a MappingAgent run after an approval, the legacy workbench screens, steps 12 to 15.
- **Done when:** `pytest -q -n 6`, both UI suites and all three Playwright stories pass; `docs/demo.md` covers 7.22.
  Push `phase-7.22`; do not merge. Run `alembic upgrade head` on dev and on Replit (migration 0040).

## Phase 7.23 — Dependency on existing data: the impact of a change, and "does this data already exist?"

Plan: `docs/plans/phase-7.23.md`. Owner ask: what depends on a feed when it changes, and whether the data already exists before
onboarding. T1 read-only dependency graph (`core/steps/impact.py`): for a feed its product columns (with the source column),
consumers (requesters of requirements selecting it, grant holders), reports and patterns that mention it, other feeds sharing an
element; for an element every feed mapping it and every product column built on it. T2 `impact_of()`: for a pending change
(column added, removed, type changed, ignored, waiting for glossary; mapping changed; element version; new code version;
schedule; pause; delete; load held; delivery late or missing) the affected products, columns, consumers and a severity
(breaking, changed, informational), computed by code. T3 an Impact panel above every approve button that touches a live feed; a
breaking impact needs a tick (UI only). T4 migration 0041 (`impact_records`, append-only, and one CHECK widened) and one in-app
notice per change per consumer. T5 an Impact tab on the feed page (lineage in SVG/CSS, recent changes with who approved them) and
"used by N feeds, M product columns" on each glossary element. T6 on upload, the overlap with existing feeds and products and the
same-file check, never blocking. T7 demo story, docs, finish.

- Rules: no model call anywhere in the phase; the tick is a UI gate, no approval rule changes; no existing guard is loosened.
- Out of scope: notifying role holders, impact on reports (listed only), history before 7.23, a digest, email, blocking an approval.
- **Done when:** `pytest -q -n 6`, both UI suites and all three Playwright stories pass; `docs/demo.md` covers 7.23.
  Push `phase-7.23`; do not merge. Run `alembic upgrade head` on dev and on Replit (migration 0041).

## Phase 7.24 — Monitoring and the Exception manager (across all feeds)

Plan: `docs/plans/phase-7.24.md`. Owner ask: "schedule, monitoring, exception manager" in one place, across all feeds. **No
migration, no new model call**: both pages read existing tables and the actions are the feed page's own endpoints. T1 `GET
/api/amaze/exceptions` (every exception group of every held load: feed, product, rule, pattern, rows flagged, sample, first seen,
age, status open / fix_proposed / waiting_owner / referred_to_provider / resolved / rerun_held / rerun_released, who decides next,
consumers affected; counts by status, feed and rule; typed outcomes). T2 Operate -> Exception manager (filters, chips, DataGrid,
group detail with the rule's Show rows, bulk Propose fixes / Approve selected / Rerun per load with per-feed outcomes). T3 `GET
/api/amaze/monitoring?date=` (one row per registered feed: schedule and today's delivery, last load, held loads, open exception
groups and drift findings, last pipeline run, next expected delivery, consumers, severity red / amber / green; recent alerts).
T4 Overview -> Monitoring (sorted red, amber, green, filters, date picker, 60 s refresh that can pause, links to the feed page
sections, fills with words in `theme.ts`). T5 menu, Operations overview links, `docs/demo.md` and the demo story.

- Rules: no model call is added (Propose fixes is the existing `ExceptionFixAgent` call); every approval is a person's, through the
  existing endpoints and their approver rules; no guard is loosened.
- Out of scope: a per-group Propose fixes endpoint, a server bulk endpoint, paused feeds on Monitoring, time-travel of fix and drift
  states for a past day, notifications from these pages.
- **Done when:** `pytest -q -n 6`, both UI suites and all three Playwright stories pass; `docs/demo.md` covers 7.24.
  Push `phase-7.24`; do not merge. No migration.

## Phase 7.25 — The defect repository

Plan: `docs/plans/phase-7.25.md`. Owner ask: every data defect recorded once, with its evidence, owner, assignee and lifecycle, so
recurring problems are tracked to closure; built in Amaze, no external tool. T1 migration 0042 (`defects`, `defect_events`,
`defect_dismissals`, the `defect_current` view and the lifecycle guard; append-only, outliving a deleted feed). T2 raise a defect
from an exception group, a drift finding, a held or failed load, a failed pipeline run, a missing or late delivery, a referred
group, a recurring pattern or by hand; evidence copied at raise time; severity default from the 7.23 impact; one open defect per
source (`already_open`). T3 `DefectDrafterAgent` (A1, read only: drafts the title and description; a person presses Raise). T4
suggested defects by code, with Raise or Dismiss. T5 Govern -> Defects (filters, counts, SLA and overdue, detail with timeline,
assign, move, link duplicate, reopen; "Next load passed: verify?" and "Recurred"). T6 notices, Monitoring, Operations overview, the
audit view and reports, the feed page's Defects tab, demo story and docs.

- Rules: no defect is raised by an agent; the one new model call is the drafter, logged like every call; no guard is loosened.
- Out of scope: role limits on who may act, a second person to verify, editing the SLA in the UI, email, attachments, bulk raise.
- **Done when:** `pytest -q -n 6`, both UI suites and all three Playwright stories pass; `docs/demo.md` covers 7.25.
  Push `phase-7.25`; do not merge. Run `alembic upgrade head` on dev and on Replit (migration 0042).

## Phase 7.26 — Three personas: Operator, Exceptions, User

Plan: `docs/plans/phase-7.26.md`. Owner ask: show three personas in action, each doing its own job. T0 design, then stop for
review. T1 the role `exception_manager` and dev user `dev-exceptions` (Eden Exceptions), migration 0043 (the role CHECKs and the
`exception_fix` approvers CHECK get a new version), exception fixes, reruns and defect actions move to `exception_manager`, the
waiver's owner step stays with the registered owner (Olive), the picker shows Operator, Exceptions, User with four-eyes off.
T2 menus and pages by persona (read-only, never hidden data). T3 notices and "who decides next" name the role. T4 demo story
and `docs/demo.md`.

- Rules: no model call added; no guard loosened (new versions accept the old shape; no row rewritten).
- Out of scope: Entra groups, a report for the exception manager, a second verifier of a defect, per-feed assignment.
- **Done when:** `pytest -q -n 6`, both UI suites and all three Playwright stories pass; `docs/demo.md` covers 7.26.
  Push `phase-7.26`; do not merge. Run `alembic upgrade head` on dev and on Replit (migration 0043).

## Phase 7.27 — Get this data: the whole table, or a part of it

Plan: `docs/plans/phase-7.27.md`. Owner feedback: the consumer page that opens on a data preview is not liked. The user gets the
whole table, or asks for a part of it and has a query built for them; they keep both the result and a saved query. T0 design (a
screen-by-screen spec), then stop for review. T1 `QuerySpec` and a compiler (no model): validated against the product's columns and
types, compiled to parameterised read-only SQL over the latest released load. T2 `QueryBuilderAgent` (A2, approver: the requester):
proposes a `QuerySpec` from the request and the product's dictionary; the person confirms or edits it before anything runs. T3 run
and deliver: whole table and query results through the same compiler, a paged result with its as-of release, CSV and XLSX, an
append-only `query_runs` record that also feeds the 7.15 reports and audit as usage. T4 saved queries (migration `0045`): versioned,
owned by the user, archived and never deleted. T5 the consumer UI per the approved T0 spec; the preview-first page is removed and
Request access stays for products the user cannot see. T6 demo story, `docs/demo.md`, `CLAUDE.md`.

- Rules: the agent only proposes a structured query; only SQL that code compiles from that structure runs (rule 2: no model output is
  executed, there is no SQL in the model's schema); entitlement stays `core/entitlement` (rules, no model) and is checked at every
  endpoint that returns rows; only released data is queried; every run is recorded; no guard is loosened.
- Out of scope: joins across products, aggregation (sum, group by), scheduled or emailed saved queries, sharing a saved query,
  un-archiving, restoring an old version in one click, free-text SQL for anyone.
- **Done when:** `pytest -q -n 6`, both UI suites and all three Playwright stories pass; `docs/demo.md` covers 7.27.
  Push `phase-7.27`; do not merge. Run `alembic upgrade head` on dev and on Replit (migration 0045).

## Phase 7.30 — Demo feedback: wording, sample records, hold a column, rule value counts

Plan: `docs/plans/phase-7.30.md`. Branch `phase-7.30` from `main` `29046e8`. **No model call is added.** T1 the onboarding step
`upload` is labelled "Onboard" (keys, routes and test ids unchanged). T2 "wait period" replaces "grace" in every label and
notification body (columns and API fields unchanged). T3 a mapping shows 2 random sample records from the feed's latest stored
file (read only; values go to the person only). T4 a cannot-map column can be held (not loaded, blocks nothing, stewards told
once, Ignore or Request later). T5 an unmappable `ABC` column in the SYN_Bond_Reference demo workbooks (**waits for a decision**,
see the plan). T6 a failing rule's values and row counts above its rows.

- Out of scope: renaming the step key, routes or menu; any change to lateness or alert timing; what any agent sees; sample records
  on other steps; expiry or reminders for holds; other workbooks; charts; distributions for passing rows.
- **Done when:** `pytest -q -n 6`, the backend UI suite, the PoC story (`REQUIRE_FOUR_EYES=true`), the operator story and the
  screens run pass. Do not merge or push.

## Phase 7.31 — SLAs by event, with escalation

Plan: `docs/plans/phase-7.31.md`. Branch `phase-7.31` from `main` `c33ee35`. Owner ask: nobody watches Monitoring at night, so a
breach is recorded within minutes and people are told level by level. **No model call is added.** T1 a feed's SLA (late, failed,
running long; up to 4 levels of minutes and backend users), a person's setting, versioned and append-only (migration `0047`).
T2 `Scheduler.schedule_every` and the `sla_check` job every `SLA_TICK_MINUTES`: breaches, escalation sends and closures, each
append-only and sent once. T3 "Check SLAs now" on Monitoring for the exception manager. T4 the SLA panel on the feed page and
Monitoring's running long and open-breach reasons. T5 the demo path.

- Out of scope: external or provider contacts, email or Teams, an onboarding step, fetching on the check, per-feed fetch times,
  drift as an event.
- **Done when:** `pytest -q -n 6`, the backend UI suite, the PoC story (`REQUIRE_FOUR_EYES=true`), the operator story, the demo
  story and the screens run pass. Do not merge or push. Run `alembic upgrade head` on dev and on Replit (migration 0047).

## Phase 7.31c — Unmapped columns are handled at Glossary requests

Plan: `docs/plans/phase-7.31c.md`. Branch `phase-7.31c` from `main` `5086003`. **No model call is added and no migration.** T1 the
Mapping step shows and decides only matched columns. T2 the choice (Request, Ignore, Hold) moves to the Glossary requests step,
which cannot complete while a column is undecided. T3 the element and then the column's mapping are decided in that step.
T4 the stories and the demo script follow the new path.

- Out of scope: how matched columns are proposed or decided, who approves, the main Glossary page.
- **Done when:** `pytest -q -n 6`, the backend UI suite, the PoC story (`REQUIRE_FOUR_EYES=true`), the operator story, the demo
  story and the screens run pass. One commit. Do not merge or push.

## Phase 7.31d — Reset the demo to a fresh start

Plan: `docs/plans/phase-7.31d.md`. Branch `phase-7.31d` from `main` `61a3521`. **No model call, no migration, no change to a
guard or trigger.** `scripts/reset_demo.py` (wrappers `reset_demo.ps1`, `reset_demo.sh`), run with the app stopped, drops and
rebuilds the app's schema, seeds the glossary and the demo products, and empties the blob, drop and pipeline folders.

- Out of scope: a button in the app, deleting single glossary items, Azure storage.
- **Done when:** `pytest -q -n 6` passes and the script has run once on the dev database. One commit. Do not merge or push.

## Phase 7.33a — One Python program per feed

Plan: `docs/plans/phase-7.33a.md`. Branch `phase-7.33a` from `main` `f3a3874`. **No model call, no migration, no change to how
the engine runs a load.** T1 the generated code gains `pipeline/<feed_code>.py`: DuckDB, a function per mapped column and per
rule, rules in parallel, each function's failure a row of `exception_log`, built from the engine's own SQL. T2 the same program
for PySpark (`pipeline/<feed_code>_spark.py`, text only). T3 the code view and README list them; the code hash changes, so a feed
runs the pipeline again before its next go-live; existing go-lives still load.

- Out of scope: deploying or scheduling the code, GitHub, the engine change for rule errors (7.33b), a UI change.
- **Done when:** `pytest -q -n 6`, the backend UI suite and the operator story pass. One commit. Do not merge or push.

## Phase 7.33b — A broken rule holds the load instead of failing it

Plan: `docs/plans/phase-7.33b.md`. Branch `phase-7.33b` from `main` `95a2eda`. **No model call.** Migration 0048. T1 in a
scheduled load a rule error is a row of the append-only `rule_errors`, the other rules run, the records are kept and step 15
holds the load whatever its score (the certification check allows held above the threshold only with a rule error). T2 the
Exception manager, the Loads section and Monitoring show it; the rule is fixed by a new version and go-live, then the existing
rerun. T3 the generated program holds with `rule_error` and times each rule out.

- Out of scope: go-live test loads (a rule error still fails them), a new action or endpoint.
- **Done when:** `pytest -q -n 6`, the backend UI suite, the PoC story (`REQUIRE_FOUR_EYES=true`), the operator story, the demo
  story and the screens run pass; `tests/test_demo_data_scores.py` passes unchanged. One commit. Do not merge or push. Run
  `alembic upgrade head` on dev and on Replit (migration 0048).

## Phase 7.32a — A feed waits for the feeds it depends on

Plan: `docs/plans/phase-7.32a.md`. Branch `phase-7.32a` from `main` `a25c82b`. **No model call.** Migration 0049. T1 a feed's
dependencies are a person's versioned, append-only setting (`feed_dependencies`; cycles, self and unregistered feeds refused).
T2 before a fetch-and-load (daily job, Load now, rerun) each dependency must have released data for the feed's business date;
otherwise nothing is fetched or loaded, a `dependency_waits` row is written and the answer is `waiting_on_dependency`. T3 the
SLA check re-tries open waits and loads the feed once they are ready; a wait whose business date is over is closed. T4 the feed
page, Monitoring and the depended-on feed's page show it. A feed others depend on cannot be deleted (`has_dependents`).

- Out of scope: cross-reference rules (7.32b), an onboarding step for dependencies, dependencies between products.
- **Done when:** `pytest -q -n 6`, the backend UI suite, the PoC story (`REQUIRE_FOUR_EYES=true`), the operator story, the demo
  story and the screens run pass; `tests/test_demo_data_scores.py` passes unchanged. One commit. Do not merge or push. Run
  `alembic upgrade head` on dev and on Replit (migration 0049).

## Phase 7.32b — A rule checks a column against another feed's released data

Plan: `docs/plans/phase-7.32b.md`. Branch `phase-7.32b` from `main` `b0efea3`. **No model call.** Migration 0050. T1 a rule
may declare references (feed code, element key); the sandbox gives each, before it is locked, as the read-only table
`ref_<feed_code>_<element_key>` (column `value`: the element's distinct values in that feed's latest released load, read by
code); an undeclared `ref_` table is refused; a feed with no released load is `reference_not_released`. T2 the template
`exists_in_feed`, offered in Rules → Add only for an element a load dependency (7.32a) has in its released product; "Write the
SQL myself" ticks references from the same list; every back-test loads the declared references. T3 a scheduled load reads the
references when it starts; one not released is a rule error (7.33b) and holds the load; a go-live test load fails on it. T4
the generated program declares each rule's references and takes them in `main(path, refs=...)`.

- Out of scope: references to anything but a feed's latest released load, joins beyond membership, the security master, an
  agent proposing reference rules.
- **Done when:** `pytest -q -n 6`, the backend UI suite, the PoC story (`REQUIRE_FOUR_EYES=true`), the operator story, the demo
  story and the screens run pass; `tests/test_demo_data_scores.py` passes unchanged. One commit. Do not merge or push. Run
  `alembic upgrade head` on dev and on Replit (migration 0050).

## Phase 7.32c — The cross-reference rule can be shown live

Plan: `docs/plans/phase-7.32c.md`. Branch `phase-7.32c` from `main` `5cc097c`. **No model call, no migration, no product
code change.** T1 `scripts/make_demo_data.py`: all but 6 of 120 `SYN_EOD_Prices` rows carry an ISIN of `SYN_Bond_Reference`
v1. T2 `tests/test_demo_reference_rule.py` adds the `isin` rule by hand and scores a prices load. T3 a short section after
Part 7 in the local demo script, and the local demo-data zip rebuilt.

- **Done when:** `pytest -q -n 6` and the demo story pass; `tests/test_demo_data_scores.py` passes unchanged. One commit. Do
  not merge or push.

## Phase 7.34 — JSON and text downloads; a saved query as an API

Plan: `docs/plans/phase-7.34.md`. Branch `phase-7.34` from `main` `2613941`. **No model call.** Migration 0051. Owner
feedback (Bhupen): "Option to create a JSON file, text file, or API." T1 beside CSV and Excel, a product's whole table and a
query run download as JSON (an array of objects, typed values) and as text (tab-separated, header row, UTF-8), through the
same compiler, limits, entitlement check and audit row. T2 the owner of a saved query creates an API key for it (shown once,
only its SHA-256 stored), lists and revokes their keys; `GET /api/market/v1/saved-queries/{id}/data?format=json|csv|txt`
with `X-Api-Key` runs the saved query's latest version as the key's user, entitlement asked on every call, one audit row per
call naming the key by id.

- Out of scope: rate limits, expiry dates, OAuth, keys for anything other than a saved query, the backend app.
- **Done when:** `pytest -q -n 6`, both UI suites, the PoC story (`REQUIRE_FOUR_EYES=true`), the operator story and the demo
  story pass; `tests/test_demo_data_scores.py` passes unchanged. One commit. Do not merge or push. Run `alembic upgrade head`
  on dev and on Replit (migration 0051).

## Phase 7.35 — A drop-folder file name with a date in it

Plan: `docs/plans/phase-7.35.md`. Branch `phase-7.35` from `main` `11baf4b`. **No model call.** Migration 0052. Owner feedback
(Bhupen): "BBG security master 02-12-2026: that is how I will receive the file." T1 per drop-folder feed, a versioned,
append-only file-name pattern (tokens `{yyyy}` `{MM}` `{dd}`, the rest literal, case-insensitive), set by the backend team in the
Schedule section (`GET/POST /api/amaze/feeds/{id}/file-pattern`); refused: no date token, a token twice, an unknown token. T2
with a pattern the drop folder takes the matching file with the latest date in its name (then the newest on disk); others are
ignored, never moved; the date is stored with the fetch as its as-of date and shown on Loads; every reader of the folder (the
daily job, Load now, the arrived-but-not-loaded check, 7.32a's waits) uses the same rule. T3 the feed page lists the files that
do not match.

- Out of scope: patterns for HTTP sources; the as-of date as the business date for SLAs or dependencies (follow-up); renaming
  or moving files.
- **Done when:** `pytest -q -n 6`, the backend UI suite, the PoC story (`REQUIRE_FOUR_EYES=true`), the operator story and the
  demo story pass; `tests/test_demo_data_scores.py` passes unchanged. One commit. Do not merge or push. Run
  `alembic upgrade head` on dev and on Replit (migration 0052).

## Phase 7.31b — Escalation to both sides, Schedule & SLA during onboarding, the summary to stakeholders

Plan: `docs/plans/phase-7.31b.md`. Branch `phase-7.31b` from `main` `578071d`. **No model call.** Migration 0053. Owner ask
(Bhupen): escalations reach the provider's people as well as ours; the schedule, SLA, escalation and dependencies are set in one
place during onboarding; the people a feed is for hear when it is onboarded. No message leaves the system: a send to someone
outside the app is recorded (`external_pending`), not delivered. T1 contacts (append-only, versioned per contact; a Contacts page
under Govern). T2 the 7.31 SLA gains a sender side and contacts as recipients; sends unique per breach, side and level. T3 the
onboarding step "Schedule & SLA" after Rules (schedule, SLA, load dependencies, file-name pattern, stakeholders: the feed page's
own settings), done when a schedule exists; go-live refused until it is done (`schedule_not_set`); older onboardings never need
it. T4 on go-live each stakeholder gets the completion summary, once per go-live.

- Out of scope: real email or Teams (`NOTIFY_PROVIDER` stays `inapp`); fetching at each feed's time; the as-of date as the
  business date; moving the schedule question out of confirm.
- **Done when:** `pytest -q -n 6`, the backend UI suite, the PoC story (`REQUIRE_FOUR_EYES=true`), the operator story, the demo
  story and the screens run pass; `tests/test_demo_data_scores.py` passes unchanged. One commit. Do not merge or push. Run
  `alembic upgrade head` on dev and on Replit (migration 0053).

## Phase 7.36 — The configured feed as code plus a scheduling file (Azure Data Factory)

Plan: `docs/plans/phase-7.36.md`. Branch `phase-7.36` from `main` `9293ed6`. **No model call. No migration.** Owner ask
(Bhupen): the configured feed becomes code plus a scheduling file an enterprise scheduler runs (Azure Data Factory, as in
MacroIQ), so the platform does not depend on our scheduler or on the LLM; completion of the job triggers a report. T1 the
generated code also holds `jobs/<feed_code>.job.json` (schedule, load dependencies, SLA ladders by side with recipients by id,
file-name pattern, the program, the completion step), built by code, byte-identical for the same input. T2 from it,
`adf/<feed_code>/pipeline.json` (check dependencies, the Spark program on Databricks, report completion) and
`adf/<feed_code>/trigger.json` (a ScheduleTrigger; none for a one-time feed); an unknown time zone is `adf_timezone_unknown`
and nothing is exported. T3 the Code view lists them; the README says what to set in ADF; the code hash changes for every
feed (a passed pipeline run must be repeated before the next go-live).

- Out of scope: deploying to ADF; Amaze's endpoints the pipeline calls (readiness and "Report completion": 7.36b); other
  schedulers; changing our runtime scheduler.
- **Done when:** `pytest -q -n 6`, the backend UI suite and the operator story pass; `tests/test_demo_data_scores.py` passes
  unchanged. One commit. Do not merge or push.

## Phase 7.37a — The security master from one Bloomberg feed (equity)

Plan: `docs/plans/phase-7.37a.md`. Branch `phase-7.37a` from `main` `ab18257`. **No model call in mastering**: it is
deterministic code, like step 13. Migration 0055. Owner ask (Bhupen): "If you implement security master, you have implemented
the heart." A released Bloomberg security master load becomes a security master: our own internal ID per security, a
cross-reference of identifiers, an equity table and an issuer table, laid out by Bhupen's sections of
`fixtures/masters/Bloomberg_SM_Feed.csv` (A -> `security_xref`; B, C, D -> `security_master`; E -> `security_equity`;
J -> `security_issuer`; F, G, H, I out). Equity only. T1 the demo file `SYN_BBG_Security_Master` v1 and v2 (one column per
unique in-scope mnemonic, 69) and one seed glossary element per mnemonic; the section map built by code into
`fixtures/masters/bbg_sections.json`. T2 a versioned, append-only master-source setting per feed (kind `security_master`,
provider `bloomberg`), one current source per kind and provider (`master_source_exists`). T3 after a master source's load is
released, in its own transaction afterwards, code masters it: an internal ID per provider identifier (`AMZ000001`...), the
cross-reference, one version per security per table when a value changed, an event for a security gone from the latest load,
one `mastering_runs` row per load (`mastered` or `mastering_failed`, the backend team told). T4 Masters -> Security master: a
list with search and a read-only detail by section with each field's load and history. T5 Part 9 of the local demo script,
the local zip rebuilt, the new feed's trust scores pinned in a test of their own.

- Out of scope: matching on any other identifier and conflicts (7.37b); a second provider and the gold copy (7.37c);
  sections F, G, H, I; corporate actions; changing how the other demo feeds load. The seed element `issuer_name` gives its
  alias `issuer` to the new element `issuer` (owner's decision); the mapping evaluator reads a frozen copy of the 33-element
  glossary (`fixtures/gold/glossary_v1.json`). Follow-up: a gold set v2 written against the grown glossary.
- **Done when:** `pytest -q -n 6`, `pytest -q -m serial`, the backend UI suite, the PoC story (`REQUIRE_FOUR_EYES=true`),
  the operator story, the demo story and the screens run pass; `tests/test_demo_data_scores.py` passes unchanged. One
  commit. Do not merge or push. Run `alembic upgrade head` on dev and on Replit (migration 0055).

## Phase 7.37b — Recognise a security by any identifier; a person decides each conflict

Plan: `docs/plans/phase-7.37b.md`. Branch `phase-7.37b` from `main` `6fdefe9`. **No model call in mastering or matching.**
Migration 0056. Owner ask (Bhupen): "I don't want you to create a security today if that already existed." T0 eight Bloomberg
columns read the seed element of the same concept (owner's decision on 7.37a plan §9); the seed glossary has 89 elements.
T1 ISIN, CUSIP, SEDOL and LEI check digits and the FIGI shape are checked when mastering; an invalid value is kept in the
cross-reference marked invalid and never matched. T2 a record is recognised by its provider id, then FIGI, ISIN with the
primary MIC, SEDOL1, CUSIP with the country (valid values only); identifiers that disagree make a match conflict, held and
not mastered, while the rest of the load masters. T3 Masters -> Match conflicts: the backend team decides Same as <internal
ID> or New security, once (append-only decisions). T4 the Masters group in Olive's and Eden's menus. T5 demo file v3, Part 9
and Part 0 of the local demo script, the local zip.

- Out of scope: a second provider and the gold copy (7.37c); the bond files' LEI check digits; sections F, G, H, I; matching
  across asset classes.
- **Done when:** `pytest -q -n 6`, `pytest -q -m serial`, the backend UI suite, the PoC story (`REQUIRE_FOUR_EYES=true`),
  the operator story, the demo story and the screens run pass; `tests/test_demo_data_scores.py` passes unchanged. One
  commit. Do not merge or push. Run `alembic upgrade head` on dev and on Replit (migration 0056), then reset the demo.

## Phase 7.37c — A second provider kept as its own copy; one gold copy from a person's hierarchy

Plan: `docs/plans/phase-7.37c.md`. Branch `phase-7.37c` from `main` `71d6c36`. **No model call in mastering, matching or
the gold copy.** Migration 0057. Owner ask (Bhupen): "You manage a copy of each and every source; you have only one security
master, the gold copy. Gold copy always has hierarchy: who wins over whom, on what field." T1 a synthetic Refinitiv-style
file (`fixtures/masters/SYN_RFT_Security_Master_v1.csv`, built by `scripts/make_demo_data.py`); its columns read the
Bloomberg file's elements where the concept is the same, five new elements otherwise. T2 Refinitiv as a second master source:
7.37b matching with PERM_ID as step 1; its values kept in its own copy (`security_source_values`); the Bloomberg tables
unchanged. T3 the gold copy hierarchy, a person's versioned setting (default provider order, per-element overrides). T4 the
gold copy (`security_gold`), recomputed field by field after each mastering, decision and hierarchy version. T5 Masters: a
security's Gold copy view, Providers and "providers disagree" on the list, Masters -> Gold copy rules. T6 Part 10 of the
local demo script, the local zip, a pinned test.

- Out of scope: more than two providers; sections F, G, H, I; corporate actions; changing the 7.37a Bloomberg tables or the
  agent's rule proposals; fixing the bond files' LEI check digits.
- **Done when:** `pytest -q -n 6`, `pytest -q -m serial`, the backend UI suite, the PoC story (`REQUIRE_FOUR_EYES=true`),
  the operator story, the demo story and the screens run pass; `tests/test_demo_data_scores.py` passes unchanged. One
  commit. Do not merge or push. Run `alembic upgrade head` on dev and on Replit (migration 0057), then reset the demo.

## Phase 7.38 — Describe a rule in words

Plan: `docs/plans/phase-7.38.md`. Branch `phase-7.38` from `main` `61d632a`. Owner's request: someone who does not know SQL
can add a rule. **Agents propose, people decide, code writes the SQL.** Migration 0058. T1 the rule spec (the condition a good
row meets; all or any; value, column comparison, one row per, exists in another feed) and its compiler: one plain SELECT of
`_row` from `curated`, fixed fragments by operator and type, values validated and escaped, typed refusals. T2 the
RuleBuilderAgent (A2, `rule_builder.v1`): words and the feed's mapped elements to a spec, a rule key and a description; no SQL in
its schema. T3 Rules -> Add rule -> **Describe it** (the default): chips, the compiled Query (read only, Copy), Preview affected
rows (every flagged row, paged), Add item only after a preview of the current chips; stored as today's manual rules. T4 the
generated program needs no change (one equivalence test). T5 Part 7 of the local demo script.

- Out of scope: the RuleRecommenderAgent's own proposals; rules across more than one other feed; SQL from the agent; the
  consumer's query builder.
- **Done when:** `pytest -q -n 6`, `pytest -q -m serial`, the backend UI suite, the PoC story (`REQUIRE_FOUR_EYES=true`),
  the operator story and the demo story pass; `tests/test_demo_data_scores.py` passes unchanged. One commit. Do not merge or
  push. Run `alembic upgrade head` on dev and on Replit (migration 0058), then reset the demo.

## Phase 7.39 — Events have SLAs and SLAs have escalation

Plan: `docs/plans/phase-7.39.md`. Branch `phase-7.39` from `main` `b590146`. Owner's request (Bhupen, 8 December): SLA
configuration is master data aimed at **teams**, each delay level states its business impact, and the screen is simple and
professional. No model call. Migration 0059. T1 Teams (versioned master data: name, side, group email, on-call number,
members), Govern -> Teams, demo teams. T2 the seeded event catalogue (`waiting_for_file`, `upstream_delayed`,
`running_long`, `wrong_format`, `empty_file`, `exceptions_over_tolerance`, `load_failed`, `success` logged only); one load
fires one event, the most specific. T3 a feed's SLA on teams (per event: SLA minutes where it has them, a ladder of level,
after, side, team, channel, impact); the migration converts every 7.31/7.31b ladder; channels other than in-app are recorded,
never sent. T4 the SLA table (Mantine Select/MultiSelect allowed here). T5 the dependency picker as a searchable
multi-select. T6 every SLA notice and the Monitoring row read event, level, impact, team and on-call number.

- Out of scope: run timeline and benchmarks (7.40); predecessors/successors and external jobs; real email or SMS; the demo
  script.
- **Done when:** `pytest -q -n 6`, `pytest -q -m serial`, the backend UI suite and (where Playwright can run) the operator
  and demo stories pass. One commit on `phase-7.39`, pushed; not merged.

## Phase 7.40 — Run timeline, benchmarks, on-call view, dependencies both ways

Plan: `docs/plans/phase-7.40.md`. Branch `phase-7.40` from `main` `64ec253`. Owner's request (Bhupen, 8 December): every run
is audited with its times, so the batch can be measured and squeezed; the person on call sees at once what happened, what it
affects, whom to call and what to do next; dependencies are set both ways, like an enterprise scheduler. No model call.
Migration 0060. T1 the run timeline of a load (`GET /api/amaze/loads/{id}/timeline`, from what is recorded; `run_events`
for the two times not recorded before: the arrival check and each dependent feed told). T2 durations and benchmarks over
the last 30 scheduled loads (Runs section, one-series chart; computed, no table). T3 the on-call panel on Monitoring
(`sla_event_types.next_step`). T4 Runs after / Runs before, with today's chain. T5 Teams members as a searchable
MultiSelect (the CLAUDE.md exception widened to the Teams page).

- Out of scope: external job nodes (7.41); real email or SMS; new events; the demo script.
- **Done when:** `pytest -q -n 6`, `pytest -q -m serial`, the backend UI suite and (where Playwright can run) the operator
  and demo stories pass. One commit on `phase-7.40`, pushed; not merged.

## Phase 7.41 — External job nodes

Plan: `docs/plans/phase-7.41.md`. Branch `phase-7.41` from `d521c3b`. A feed can depend on a job that Amaze does not run
(an upstream system's batch). The job reports through `POST /api/external/jobs/{code}/runs` with the service key
`X-Amaze-Service-Key`; until it has reported `finished` for the feed's business date the feed waits exactly as for a
dependency feed (7.32a's gate, the open wait, `upstream_delayed`). No model call, no approval. Migration 0061. T1
`external_jobs` (versioned like teams), `external_job_runs` (append-only), `depends_on_jobs`, `waiting_on_jobs`. T2
readiness in `core/steps/dependencies.py`. T3 the endpoint (`apps/api/service_auth.py`, typed outcomes, the waits retried
after a finished report). T4 the External jobs page (Operate) and job dependencies in the Dependencies panel. T5
`scripts/report_external_job.py`.

- Out of scope: polling outside systems; a person marking a job done; the ADF endpoints (7.36b); expected times or SLAs per
  job; deleting a job; run-timeline events for jobs; the demo script.
- **Done when:** the pytest files added or changed and the touched UI test files pass on Replit (the laptop runs the full
  suite and Playwright). One commit on `phase-7.41`, pushed; not merged.

## Phase 8 — Azure move (on the office laptop)

- Implement `AzureOpenAIProvider`; run the evaluation script against the gold mappings and compare with the mock.
- Implement Azure Blob, Functions timer, Entra ID, Key Vault and email or Teams adapters.
- Point `DATABASE_URL` at the office laptop's PostgreSQL first, run the migrations and the full test suite, then at Azure Database for PostgreSQL.
- Fill in the Bicep templates; deploy to the company subscription. Add containers here only if the Azure hosting choice needs them.
- Switch adapters by environment variables only. No business logic changes.
- **Done when:** the same Playwright test passes against the Azure deployment.

## Out of scope for the PoC

Composition engine (stub only), full mastering survivorship, value drift agent (step 16), exception investigation agent (step 14), streaming delivery, multiple tenants.
