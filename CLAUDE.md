# Amaze for CM — Proof of Concept

This file tells Claude Code what this repository is and the rules it must follow. Read it fully before every task.

## What this is

A proof of concept (PoC) of the redesigned Amaze for Capital Markets: an agentic data onboarding and consumption system. It proves one end-to-end path. A bigger team builds the production system after approval, so favour clear structure and replaceable parts over completeness.

The system is three platforms, in the order data moves:

1. **Custom data product (ingestion only).** Activates only when an end user asks for data that Amaze has not produced and no known source has. It finds external sources, lists them to the requester with the approvals needed, and once the requester picks one, a daily scheduler fetches new data into Amaze.
2. **Amaze.** The backend team's platform. Onboards each feed once (steps 01–11), then runs every load (steps 12–16).
3. **Data product consumption.** The only platform end users see. Search first, reuse, compose or create; build new only when needed (steps 17–22).

## Non-negotiable rules

1. **AI proposes; people decide; rules execute.** An agent never changes configuration or data directly. It writes a *proposal*. A named person approves or rejects it. Only approved proposals become versioned configuration.
2. **No model call in the run engine (step 13) or in entitlement decisions.** These are deterministic code only.
3. **Every negative outcome is explicit.** Each step returns a typed result: success or one of its named negative outcomes (see the step table). Never return a bare error for an expected case.
4. **Every AI proposal is logged** with the agent name, provider, model and version, prompt version, input reference, output, and who approved or rejected it.
5. **Everything Azure sits behind an interface** (see Placeholders). Local implementations run on a Windows laptop with no containers; Azure implementations are switched on by configuration. Business logic never imports an Azure SDK directly.
6. **Voided on 2026-11-22.** The rule was "synthetic data only". The code now lives only on company-approved servers (the company GitHub repository and Replit), so client files, client names and real vendor data may be used. Secrets still never go in the repository: `.env` locally, Replit Secrets on Replit. Three tests still check that today's fixtures are synthetic (`tests/test_source_catalogue.py`, `tests/test_glossary_seed.py`, `tests/test_demo_seed.py`); change them in the phase that brings in real data. Phase 7.37a brought real Bloomberg field names
into the seed glossary: `tests/test_glossary_seed.py` now checks only the 33 original elements.
7. **Configuration is versioned, never edited in place.** A change creates a new version.

**Exception to rules 1/7 (phase 7.9):** a feed may be hard-deleted only through `amaze_delete_feed()`; its deletion is recorded in `feed_deletions`. Nothing else deletes from an append-only table (the guards allow a DELETE only while `amaze.deleting_feed` names the row's own feed). Glossary elements and their proposals are kept. **Phase 7.16 adds one more:** a `feed_profiles` row may be deleted only through `amaze_erase_profiles()`, which keeps the latest profile and every profile a registration, sign-off, glossary run, arrival, code version or report points to, and records the erase in `profile_erasures`.

## Tech stack

**Phase 7.39 exception to “selects stay native” (widened in phases 7.40 and 7.41):** only the SLA table, the dependency
picker, the Teams page and the External jobs page may use Mantine `Select` and `MultiSelect`. Keep the existing theme and
`CONTRAST_PAIRS`. Team membership is one searchable `MultiSelect` (Members, grouped App users and Contacts); the dependency
picker is two (Runs after, grouped Feeds and External jobs, and Runs before); an external job's owner team is one
searchable `Select`.

- Backend: Python 3.14 (3.14.5 on this laptop and the office laptop; `requires-python = ">=3.14,<3.15"`), FastAPI, Pydantic v2, SQLAlchemy 2, Alembic. Create the venv with `py -3.14`.
- Data: PostgreSQL 18 (any 18.x minor) on both laptops (stores and repositories). Use no PostgreSQL feature newer than 14 until the Azure Database for PostgreSQL version is confirmed. DuckDB (`duckdb==1.5.6`, in memory; profiling, and later SQL rules, on files without staging).
- Frontend: React + TypeScript (Vite). Two apps: `backend-ui` (Amaze, backend team) and `consumer-ui` (consumption, end users). One look (phase 7.5): Mantine 9.7.4 and `src/theme.ts`, byte-identical in both apps (the Hexaware palette, derived dark values, every text/background pair in `CONTRAST_PAIRS` at 4.5:1; `tests/test_ui_shared_look.py` checks it). Warning, info and the current-state marker are fills, never text. Selects stay native (`NativeSelect`), checkboxes and radios native inputs, and a disabled button carries `disabled`: the Playwright story relies on all three.
- Local runtime: no containers. PostgreSQL installed directly on Windows. PowerShell scripts are plain ASCII so Windows PowerShell 5.1 reads them correctly. Files go to a local folder (`STORAGE_PROVIDER=local`). The API runs with uvicorn in a Python virtual environment and the two UIs with `npm run dev`. `scripts/dev.ps1` starts all three; `scripts/setup_db.ps1` creates the database and its user.
- Infrastructure as code: Bicep under `infra/`.
- Tests: pytest, and the full run is `pytest -q -n 6` (pytest-xdist: each worker has its own schema `w_<worker>` of `amaze_test`, so no test reads another worker's schema; one file still runs serially). Playwright for one end-to-end test of the PoC path, in `e2e/`: it starts the API and both UIs itself on `amaze_test`, schema `e2e_story`, never on `amaze` (`cd e2e; npx playwright test`). Component checks in each UI (`npm --prefix apps\<ui> test`: vitest, jsdom, a stubbed `fetch` from `src/test/fixtures.ts`; run from a path with an upper-case drive letter). The screens run (`e2e/playwright.screens.config.ts`, `e2e/screens/screens.spec.ts`) repeats the story's path and writes `docs/phase75-screenshots/<SHOTS_SET>/`; a change to the story needs the same change there.

## Repository layout

```
apps/
  api/                    FastAPI app, routers per platform; jobs.py: the one daily source fetch, registered
                          at every start-up, reading the feeds table when it runs; and GlossaryRuns, the
                          step 05 worker: kicked (Scheduler.run_soon) after the commit that queues a run,
                          and once at start-up for queued runs and expired leases
  backend-ui/             Amaze workbenches (data owner, steward, glossary owner, operations)
  consumer-ui/            Marketplace portal for end users
core/
  domain/                 Pydantic models: Feed, Requirement, Proposal, Mapping, Rule, Load, Product, ...
  repositories/           Tables (tables.py), named errors (errors.py) and one repository per model.
                          Repositories flush but never commit; the caller owns the transaction.
  proposal_log.py         ProposalLog.record(): one row per model call (rule 4)
  seed.py                 python -m core.seed: loads the synthetic glossary (fixtures/glossary/);
                          --demo loads the demo products (fixtures/demo/, codes start with demo_)
  steps/                  One module per step (s1_scope.py ... s22_monitor.py); each returns a typed StepResult
                          (result.py: a Pydantic union discriminated on `outcome`). Also matching.py (request
                          text to glossary elements), routing.py (routing checks), request_data.py (one
                          "Request this data", end to end) and errors.py (refused step input). Phase 3:
                          known_source.py (Known source?), s1_scope.py, s2_sources.py, s3_pick.py, s4_fetch.py
                          (S1-S4), release.py (release a selected source) and requirement_page.py (what the
                          requester sees, and every requester message). Phase 4: profiling.py (DuckDB in
                          memory over one CSV, and coverage against each requirement), s02_profile.py,
                          s03_signoff.py, s04_register.py (steps 02-04) and feed_page.py (what the backend
                          team sees about one feed). Phase 5: candidates.py (at most 10 candidate elements
                          per column or term, scored on names, aliases and type), s05_glossary.py (queue,
                          claim and record a glossary builder run; the owner's decision) and s06_map.py
                          (propose mappings; the steward's decision). Phase 6: rule_candidates.py (at most 5
                          rule templates per mapped element), s09_rules.py (propose and back-test rules; the
                          steward's, then the checker's decision) and s11_go_live.py (prepare: checks, a test
                          load, the summary; the owner's decision). Phase 7: s12_arrival.py (arrival and
                          structure of a scheduled delivery; also the stale clear and late_alert),
                          s15_certify.py (the trust score) and s20_create_product.py (the feed's product and
                          the requester's state; also finish_scheduled_load(), the one finishing transaction).
                          A step that needs an agent receives it
                          as an argument, so core/steps never imports agents
  engine/                 Deterministic run engine (step 13). No AI imports allowed here. run.py (plan_load,
                          execute_load, record_load), curate.py (the cast), passthrough.py (mastering and
                          transformations are a marked pass-through) and sandbox.py (the locked-down DuckDB
                          every agent-proposed SQL rule runs in; nothing else runs rule SQL). Phase 7.27:
                          query_compile.py (a QuerySpec to parameterised read-only SQL over a released load; the only place a
                          consumer's query becomes SQL, with no text from a person or a model in the statement). Phase
                          7.38: rule_compile.py (a RuleSpec to one rule SELECT over curated; the only writer of a
                          described rule's SQL, values checked and written as literals)
  entitlement/            Rules-based entitlement decisions (decide.py). No AI imports allowed here.
agents/
  base.py                 Agent base class. Agent.run() is the only path to the model: it calls the
                          LLMProvider, stores the input, logs the call, then creates the proposals. A
                          subclass that defines run() is refused when the class is created
  registry.py             Agent registry, current prompt versions and a hash of every prompt file
  prompt_loader.py        Loads and renders prompts/<prompt_id>.<version>.yaml
  <agent_name>.py         One file per agent
  evaluation.py           Scores a provider's mappings against fixtures/gold/mappings.json;
                          evaluate_mappings.py runs it (logs to EVAL_DATABASE_URL, never DATABASE_URL)
  prompts/                Versioned prompt templates (YAML). Never edit one: save a new version
ports/                    Ports (interfaces) and adapters — see Placeholders. Named ports/, not
                          platform/, because a package named platform hides Python's own platform module.
                          ports/__init__.py stays empty; each port's factory lives in its own package.
  db/                     Database engine, session and table base class (selected by DATABASE_URL)
  llm/                    LLMProvider: mock (default), azure_openai (stub)
  storage/                BlobStore: local, azure_blob (stub)
  scheduler/              Scheduler: local (APScheduler), azure_functions (stub)
  identity/               Identity: dev users, entra_id (stub)
  secrets/                Secrets: env file, key_vault (stub)
  notify/                 Notifier: in-app, email/Teams (stub)
  external_agents/        ExternalAgent (phase 7.18): none (default, never called) | hexaware (a stub until their API is known).
                          Only agents/base.py calls it: EXTERNAL_AGENT_FOR=<agent name> routes that one agent through it,
                          logged with the adapter's provider; a failure is ExternalAgentUnavailable (503
                          external_agent_unavailable) and writes nothing. core/ never imports it (a test enforces this)
  pipeline/               Pipeline (phase 7.17): local = a git repository of its own under PIPELINE_REPO_ROOT (one folder
                          per feed, one commit per code version, never this repository), azure_devops (stub)
  connectors/             Source connectors: local file, HTTP (for the custom data product), and the source
                          catalogue (catalogue.py; each entry's columns name the file column of every
                          declared field). HTTP reaches only SOURCE_HTTP_ALLOWED_HOSTS (this machine until
                          the Azure move) and never follows a redirect
migrations/               Alembic migrations (alembic.ini at the repository root)
scripts/                  setup_db.ps1, dev.ps1 (PowerShell, Windows)
infra/                    Bicep templates (placeholders until the Azure move)
fixtures/                 Synthetic feeds, sample files, glossary seed, gold mappings for evaluation;
                          sources/: the synthetic source catalogue and its files (codes start with syn_)
                          e2e/: the file the Playwright story swaps in for its held delivery
e2e/                      The Playwright story (phase 7): prepare.py rebuilds schema e2e_story of amaze_test,
                          serve_api.py serves it (DAILY_JOB_ENABLED=false, mock provider, own drop folder,
                          REQUIRE_FOUR_EYES from the environment, false by default), tests/poc_story.spec.ts is the
                          test (run with REQUIRE_FOUR_EYES=true). Phase 7.8: tests/operator_story.spec.ts (one
                          operator, upload to download) and screens/workspace.spec.ts (its shots, config
                          playwright.workspace.config.ts) share one path, operator_flow.ts
tests/
```

## Placeholders (fill these after the move to the office laptop)

Every adapter below is selected by an environment variable. The default is the local one. Azure adapters exist as stubs: correct class, correct method signatures, configuration keys read from the environment, and `NotImplementedError("Azure adapter: implement after move")` in the body. Tests run against the local adapters only.

| Port | Local (now) | Azure (after the move) | Selector |
|---|---|---|---|
| `LLMProvider` | `MockProvider`: deterministic, rule- and fixture-based proposals | `AzureOpenAIProvider` | `LLM_PROVIDER=mock\|azure_openai` |
| `BlobStore` | Local folder | Azure Blob / Data Lake Storage Gen2 | `STORAGE_PROVIDER=local\|azure_blob` |
| `Scheduler` | APScheduler inside the API | Azure Functions timer trigger | `SCHEDULER_PROVIDER=local\|azure_functions` |
| `Identity` | Seeded dev users with roles | Microsoft Entra ID | `IDENTITY_PROVIDER=dev\|entra_id` |
| `Secrets` | `.env` file | Azure Key Vault | `SECRETS_PROVIDER=env\|key_vault` |
| `Notifier` | In-app notifications table | Email or Teams | `NOTIFY_PROVIDER=inapp\|email` |
| `Pipeline` | Git repository of its own (`PIPELINE_REPO_ROOT`) | Azure DevOps repository | `PIPELINE_PROVIDER=local\|azure_devops` |
| `ExternalAgent` (phase 7.18) | none (nothing is called) | Hexaware in-house data agents (stub until their API is known) | `EXTERNAL_AGENT_PROVIDER=none\|hexaware`, `EXTERNAL_AGENT_FOR=<agent name>` |
| Database | Local PostgreSQL (Windows install) | Azure Database for PostgreSQL | `DATABASE_URL` |

### LLMProvider contract

```python
class LLMProvider(Protocol):
    name: str            # "mock" | "azure_openai"
    def complete(self, *, prompt_id: str, prompt_version: str, messages: list[Message],
                 response_schema: type[BaseModel], temperature: float = 0.0) -> LLMResult: ...

class LLMResult(BaseModel):
    output: BaseModel          # validated against response_schema
    provider: str
    model: str                 # deployment name for Azure OpenAI
    model_version: str
    prompt_id: str
    prompt_version: str
    latency_ms: int
    raw_ref: str | None        # pointer to the stored raw response
```

- `MockProvider` must return outputs that validate against the same `response_schema`, built from fixtures and simple heuristics (for example, name similarity for glossary mapping). It must be deterministic so tests and demos are repeatable.
- `AzureOpenAIProvider` reads `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_DEPLOYMENT`, `AZURE_OPENAI_API_VERSION`, and either `AZURE_OPENAI_API_KEY` or Entra ID through `DefaultAzureCredential` when `AZURE_OPENAI_AUTH=entra`. It uses structured outputs against `response_schema`. Stub only until the move.
- Agents call only `LLMProvider`. No agent imports an SDK.
- Every call goes through `ProposalLog.record(...)` before the proposal is shown to a person.

## Agents in the PoC

Each agent extends `agents/base.Agent`, declares `autonomy` (A1 assist or A2 recommend; A3 is not used in the PoC) and `approver_roles` (an ordered tuple, each role once; `()` for a read-only agent), and returns a `Proposal`.

| Step | Agent | Autonomy | Approver |
|---|---|---|---|
| S1 | IntentAgent: scope (public or private, who provides, where to search) | A2 | Requester |
| S2 | SourceDiscoveryAgent: candidate sources with coverage, licence, approvals needed | A2 | Requester picks (S3) |
| 02 | ProfilerAgent: summarises the DuckDB profile against the requirement | A2 | Backend team (03) |
| 05 | GlossaryBuilderAgent: new columns only (a new element, or an alias on an existing one), runs in the background | A2 | Glossary owner |
| 06 | MappingAgent: source fields to the standard model | A2 | Data steward |
| 09 | RuleRecommenderAgent: SQL rules, back-tested on past loads | A2 | Steward, then checker |
| 11 | ReviewSummariserAgent: summary for go-live | A1 | Data owner |
| 17 | DiscoveryAssistant: search by element, domain or purpose | A2 | — (read only) |
| 7.27 | QueryBuilderAgent: a request and one product's dictionary to a structured query (QuerySpec: columns, filters, sort) | A2 | Requester (who asked) |
| 7.38 | RuleBuilderAgent: a person's words and the feed's mapped elements to a rule spec (RuleSpec; no SQL), a key and a description | A2 | Data steward (who asked) |

Step 12's structure check is deterministic (no agent). Step 13 and entitlement have no agent.

## Steps and negative outcomes in the PoC

Implement these as typed results in `core/steps/`. Names in `snake_case`.

- **17 Discover**: `found`, `not_entitled_visible` (shown, with the route to access)
- **Get this data (phase 7.27)**: the compiler's `unknown_column`, `bad_operator_for_type`, `bad_value`, `bad_spec`; a run's `product_not_found`,
  `not_entitled`, `no_released_data`, `too_many_rows`, `timed_out`; a saved query's `columns_removed`, `nothing_left`, `not_your_query`
- **Describe a rule (phase 7.38)**: `rule_spec_built`, `rule_compiled`, `rule_previewed`, `rule_spec_abandoned`; the compiler's
  `unknown_column`, `bad_operator_for_type`, `bad_value`, `type_mismatch`, `bad_spec`, `reference_not_allowed`; a preview's
  `no_file`, `sql_refused`, `reference_not_released`; Add item's `preview_required` (409) and `not_your_rule_spec` (403)
- **Save as API (phase 7.34)**: `api_key_created`, `api_keys_listed`, `api_key_revoked`, `already_revoked`; a call's `key_invalid`,
  `not_your_query`, `query_archived` (then the run's outcomes above)
- **Routing checks**: `reuse`, `compose` (stub for PoC), `create_product`, `raise_requirement`
- **01 Define requirement**: `defined`, `element_not_in_glossary`
- **Known source?**: `known_source` → 02, `no_known_source` → S1
- **S1–S4**: `scoped`, `scope_not_confirmed`; `sources_listed`, `no_fit`; `source_picked`, `approval_missing`; `fetched`, `source_down`
- **00 Intake (phase 7.8, an uploaded file)**: `inspected`, `uploaded`, `table_extracted`; `too_large`, `unsupported_format`, `not_a_table`, `needs_image_extraction`
- **02 Profile**: `profiled`, `spec_only_low_confidence`
- **03 Sign off**: `meets`, `meets_with_gaps`, `rejected` (reasons kept, requester told)
- **04 Register**: `registered`, `duplicate_linked`, `no_owner`
- **05 Glossary**: `proposed`, `duplicate_alias`, `conflict_to_owner`
- **06 Map**: `mapped`, `tie_to_steward`, `no_element_back_to_05`
- **09 Validation**: `rules_proposed`, `flags_most_history_returned`
- **10 Transform (phase 7.8)**: `transforms_proposed`, `nothing_to_transform` (the steward's decision; the engine applies approved transformations, no model call)
- **11 Approve**: `approved_scheduled`, `rejected_back_to_step`, `test_failed_held`
- **12 Arrival and structure**: `on_time_complete`, `late_alert`, `resent_quarantined`, `additive_parked`, `breaking_held`
- **13 Run**: `stage_completed` per stage, `failed_rolled_back`
- **15 Certify**: `released`, `held_consumers_warned`
- **20 Create product**: `created`, `data_not_in_domains`
- **Mastering (phase 7.37a, after step 15)**: `mastered`, `mastering_failed`, `already_mastered`, `not_released`,
  `not_a_master_source`; the setting's `master_source_exists`; the Masters page's `security_not_found`
- **Match conflicts (phase 7.37b)**: `conflicts_listed`, `conflict_decided`; refused `conflict_not_found`,
  `conflict_already_decided`, `choice_not_offered`
- Requester messages: "Your data is getting onboarded; we will notify you once it is ready.", then "Ready" or "Access restricted".

## Plugins used in this project, and which one wins

Installed in Claude Code: Superpowers, Karpathy guidelines, Claude Octopus, i-have-adhd. **In this setup the plugins do not load.** The Superpowers and Karpathy method below is followed by hand, task by task: before code, list any assumption the plan does not state and stop if it changes scope; touch only the files the plan names (any other is a recorded deviation); tests first, the failing summary line pasted (RED), then the least code that passes and its summary line (GREEN); an unexpected failure is reproduced and its root cause written down before it is fixed; every claim in a report is backed by pasted output. Octopus reviews are done by hand too.

Installed as skills (files under `%USERPROFILE%\.agents\skills\`, not plugins): addyosmani/agent-skills and Ponytail. Graphify is a local tool (in `.venv`; `graphify-out/` and `.claude/` are not committed, and Replit has no graphify). OmniRoute is not used: other providers need sponsor approval.

Order of precedence when they disagree:

1. **This file's non-negotiable rules** override every plugin.
2. **Superpowers** is the working method: brainstorm, write the plan, test first, execute, review. Use it instead of ad-hoc planning. Plans go in `docs/plans/`, one per phase of `BUILD_PLAN.md`.
3. **Karpathy guidelines** apply to every change: surface assumptions first, keep it simple, change only what the task needs, and define how the result will be checked.
4. **agent-skills** (addyosmani) apply where Superpowers is silent.
5. **Ponytail** (level full): the least code that solves the task, never at the cost of a typed negative outcome, a test or a guard.
6. **i-have-adhd** shapes replies to the developer: answer first, numbered steps, no filler. It changes how replies read, never what gets checked or reported. Problems, risks and failed tests are always stated.
7. **Claude Octopus** is off by default. Turn it on for a review at the end of each phase, then off again. Use the Claude provider only. Do not configure other AI providers (Codex, Gemini or others) in this repository unless the project sponsor has approved sending code to them.

## How to work in this repo

- Follow the Superpowers flow for each phase: brainstorm → plan in `docs/plans/` → tests for the step's negative outcomes first → implement → review.
- Keep `core/engine/`, `core/entitlement/`, `core/domain/`, `core/repositories/` and `core/steps/` free of `agents` and `ports.llm` imports; a test enforces this. An agent-backed step receives its agent as an argument; the API builds the agent (phase 3 plan, assumption 22). No file outside `agents/base.py` calls `.complete(`; a test enforces this too.
- Every step that changes a requirement (or any row others may change at the same time) locks that row first (`RequirementRepository.lock()`), and the API maps each named conflict to 409, never 500 (`apps/api/transactions.py`).
- One lock order for every step that takes more than one lock (phase 4 plan, assumption 46): the advisory lock on the source code (`lock_source()`), then the feed row (`FeedRepository.lock()`, `FOR NO KEY UPDATE`), then the requirement rows in id order. The next version of a feed's profile, sign-off or registration is read only after the feed row is locked. Phase 5 extends it (phase 5 plan, assumption 49): source lock, feed row, proposal row, requirements, the `glossary_runs` row, then the glossary advisory lock (`GlossaryRepository.lock()`); the next mapping or element version is read only after the feed row or the glossary lock is held. Phase 6 extends it again (phase 6 plan, assumption 36): source lock, feed row, proposal row, requirements, the `glossary_runs` row, the glossary lock, then the load row (`LoadRepository.lock()`); the next rule or go-live version is read only after the feed row is locked.
- Phase 7.36e (`docs/plans/phase-7.36e.md`, no migration, no model call): every onboarding action starts with
  `lock_onboarding()` (source lock, feed row, then the onboarding row), so it takes `sign_off()`'s order; never lock the
  onboarding row first in an action. Tests of lateness use an injected `now` and set the go-live's own time
  (`tests/test_sla_check.py`, `live_feed(live_at=)`; `SLA_TEST_NOW` moves it), never the wall clock. A wall-clock limit is
  asserted only through the `within` fixture on a test marked `serial`: `pytest -q -n 6` runs it without the limit and
  `pytest -q -m serial` checks it.
- Agent-proposed SQL runs only in `core/engine/sandbox.py`: the one file is read into memory, then `enable_external_access` is switched off and the configuration locked, and only then does a rule run, as exactly one plain SELECT with a `_row` column, under `RULE_TIMEOUT_SECONDS`. No other code runs rule SQL. The engine reads only `MappingRepository.current_for_feed()` and `RuleRepository.current_for_feed()`; an unmapped column is not loaded; a value that does not cast holds the whole file (`failed_rolled_back`); a scheduled load runs only the configuration the latest go-live approved. A load, its stages and its records are written by `record_load()` in one savepoint: a failed file leaves no standard record.
- From `0018` (phase 6 plan, section 6): a `rule` proposal has a feed and names its rule key and SQL, one pending rule per feed and key and one pending summary per feed; a `rules` row matches its approved proposal; `feed_go_lives`, `load_stages` and `standard_records` are append-only; a go-live needs an approved review summary of the feed, decided by the owner named at registration, pinning the current mapping ids, rule ids and a loaded test load; a load moves only received to loaded or failed_rolled_back (a loaded one on to held or released) with its proof, one received load per feed, stages in order, records only for a received load of the same feed. Never work around these triggers.
- From `0019` (phase 7 plan, section 6): a `go_live_test` load has no arrival, and a scheduled load's arrival (SHA-256, outcome, detail) is set once, while it is received; a scheduled load is `loaded` or `failed_rolled_back` only after step 12 passed it (`on_time_complete` or `additive_parked`), `quarantined` only as `resent_quarantined`, `held` on arrival only as `breaking_held`, `abandoned` (a load a dead process left received) with a failure and no stage or record, and a loaded scheduled load becomes `released` or `held` only with its `load_certifications` row (append-only; the database recounts rows and flagged rows and checks the score and the outcome); a product with a feed is of a registered feed that has a released load, has the latest registration's owner and visibility, and is the feed's only product; a glossary run's reason may be `structure_change`. Never work around these triggers.
- Step 12 runs on every scheduled load between the fetch and the engine, with no model call and no database connection held while the file is read: a file byte for byte the same as an earlier loaded, released or held load is `resent_quarantined`; a template column (the feed's latest profile) missing, or no CSV table, is `breaking_held`; new columns are `additive_parked` (a new profile and a `structure_change` glossary run); `plan_load()` refuses a scheduled load step 12 has not passed. Steps 13, 15 and 20 then run in one transaction (`finish_scheduled_load()`: the feed row, the requirements selecting the feed in id order, the load row; steps 15 and 20 inside the engine's savepoint), so a refusal fails the load naming the step. The trust score is 100 x unflagged rows / rows; at or above `TRUST_RELEASE_THRESHOLD` the load is released and step 20 creates the feed's product and readies each waiting requirement, below it the load is held and its consumers are warned.
- From `0037` (phase 7.17, `docs/plans/phase-7.17.md`): every new go-live needs a `passed` row of `pipeline_runs` for its feed and the SHA-256 of the code version it pins; `decide_go_live()` asks first (`PipelineNotPassed`, 409). A run is append-only evidence (stages commit, sql_parse, rule_check, test_load; the database recomputes the outcome), made by `core/steps/pipeline.py` with no model call, no database connection held and a dry test load that writes nothing. Tests commit to a temporary pipeline repository (`tests/conftest.py`); no test or story writes `data/pipeline-repo`. Never work around the trigger.
- From `0038` (phase 7.19, `docs/plans/phase-7.19.md`): a `glossary_import` proposal is one element row of an uploaded glossary file
  (`core/steps/glossary_upload.py`, `POST /api/amaze/glossary/uploads`): made by a person (`origin = 'manual'`, the uploader as
  author, no logged call: no model is called), no feed, decided by the `glossary_owner` alone. Approving it writes version 1 of a
  new key or the key's next version (`GlossaryRepository.add_import()`), never an edit in place; an alias another element holds
  cannot be approved (the database checks it too). Only these guards have a version that knows the kind: `ck_proposals_kind`,
  `ck_proposals_manual_kinds`, `amaze_require_approved_proposal()` and `amaze_require_glossary_option()`; every glossary or
  mapping proposal of another kind still needs a feed. `glossary_uploads` is append-only. A released load adds the elements the
  feed's current mappings gained to the feed's product (`core/steps/product_columns.py`; `product_elements` only grows), and
  `product_page._columns()` shows a feed's product only the elements its current mappings name. Never work around these checks.
- Phase 7.20 (`docs/plans/phase-7.20.md`): `GET /api/amaze/rules/{proposal_or_rule_id}/rows` (`core/steps/rule_rows.py`) is read only,
  with no model call and no migration. A rule proposal that is not approved runs in `core/engine/sandbox.py` on the feed's latest
  fetched file through `draft_config()`, in `draft_rows()`, which takes no session (read, end the transaction, then run); an
  approved rule or a `rules` id reads the newest load's `standard_records` flags, with no SQL run. The answer is a typed result:
  `rows_shown`, `rule_not_found`, `no_file`, `sql_refused`. Page size is cut to `RULE_ROWS_MAX_SIZE`.
- From `0039` (phase 7.21, `docs/plans/phase-7.21.md`): a feed's schedule (`feed_schedules`: one-time or recurring; daily, business
  days, weekly or monthly; expected time, grace, time zone, notify owner) is a person's setting, not a proposal: no model call.
  It is append-only and versioned (the guard needs the previous version plus 1; a change is a new version, never an edit); the
  question "Recurring feed or one-time load?" is required by `POST /api/amaze/uploads/{id}/confirm` and written with the feed.
  `core/steps/deliveries.py` (no model, no clock of its own) matches each expected delivery to its scheduled load, by the schedule
  version in force when it was due, with typed results `deliveries_shown`, `one_time_shown`, `schedule_not_set`; a missing delivery
  tells the owner once (`delivery_alerts`, one row per feed and due time) through the daily job. Deliveries are judged on the load's
  `received_at` (when Amaze took the file in), not on when the source sent it. `amaze_delete_feed()` also deletes the schedules and
  alerts. Never work around these checks.
- Phase 7.22 (`docs/plans/phase-7.22.md`, migration `0040`): the onboarding is Profile, **Mapping**, **Glossary requests**,
  Transformations, Rules, Go-live, First load, Product ready (the step key `glossary` is kept; the database checks the nine
  names, not their order). "Run all agents" (7.13 chain mode) is gone: no `run_mode` use, no chain worker or review, no
  `core/steps/drafts.py`; 0032's tables and the `run_mode` column stay, unused. The onboarding's registration queues **no**
  glossary run (`register_feed(queue_glossary=False)`; the workbench path keeps `True`), and the mapping step maps to the
  existing glossary only (`record_mappings(send_back=False)`). A column no element fits is **derived**, not a proposal
  (`core/steps/cannot_map.py`: the typed outcome `no_element_back_to_05` is written in the mapping `agent_done` event); a person
  chooses per column through `POST /onboardings/{id}/cannot-map`: **ignore** (the existing excluded manual mapping) or
  **request** (a glossary run for those columns only, reason `column_requested`, event `glossary_requested`, no model call at
  the decision). `decide_element()` makes the requested column's mapping proposal by code in the same transaction: `origin
  'manual'`, `author` the person who pressed Request, pending for the steward, no model call and no logged call row. The Glossary
  requests step never blocks (an element the person cannot or will not approve stays pending: "waiting for glossary (not loaded
  yet)"), and an ignored or requested column never blocks go-live; the completion report, the feed page and the product page name
  both lists (`columns_not_loaded()`). A requested column approved after Transformations gets no transformation or rule from that
  session (the report says "No rules yet"). `TransformationRepository.rejected_steps()`: a transformation a person rejected with a
  reason is not proposed again for that column and op (prompt `transformation.v3`; the agent also drops the op in code).
  Migration 0040 changed two CHECK constraints (`ck_glossary_runs_reason`, `ck_onboarding_events_event`) and no trigger.
- Phase 7.31 (`docs/plans/phase-7.31.md`, migration `0047`): SLAs by event, with escalation. **No model call is added.** A feed's
  SLA (`sla_configs` + `sla_levels`) is a person's setting, never a proposal: versioned and append-only (the guard needs the
  previous version plus 1), set by `backend_team` or `exception_manager` (`GET/POST /api/amaze/feeds/{id}/sla`: `sla_shown`,
  `sla_not_set`, `sla_saved`; 422 for a bad ladder). Events `late`, `failed` (a scheduled load `failed_rolled_back` or `held`),
  `running_long` (still received `running_long_minutes` after `received_at`); drift is not one. Up to 4 levels each: level 1 at
  0 minutes, then strictly more, one or more backend users; the database refuses a gap, non-increasing minutes, no recipient, a
  level on an old version and `late` on a one-time feed; an unknown user is the step's 422 (Identity, not the database). The
  check (`core/steps/sla_check.py`, no clock, no fetch, no load) runs as job `sla_check` every `SLA_TICK_MINUTES` while
  `SLA_CHECK_ENABLED` (false in `e2e/serve_api.py` and `tests/conftest.py`), through `Scheduler.schedule_every()`, and as
  "Check SLAs now" (`POST /api/amaze/sla/check`, exception manager, `sla_checked`). Per feed, one transaction, feed row locked
  first: close, open, send. `sla_breaches` (one per feed, event and due instant or load), `escalation_sends` (one per breach and
  level, written before anyone is told; level n needs n-1; none after a closure) and `breach_closures` are append-only. Late is
  judged by `deliveries_for_feed()`; a drop-folder file newer than the last fetch opens no late breach; a breach moment older
  than 24 hours is not opened. `record_missing_alerts()` skips a feed whose SLA has a late level. Monitoring: an open
  running_long breach is amber "Running long"; each open breach adds "SLA <event> open at level <n>", which colours nothing.
  Every SLA table has a `feed_id`, and `amaze_delete_feed()` (new version) deletes them. Never work around these checks.
- Phase 7.32a (`docs/plans/phase-7.32a.md`, migration `0049`): a feed waits for the feeds it depends on. **No model call.** A
  feed's dependencies are a person's setting (`backend_team`), never a proposal: `feed_dependencies` holds one version per change
  with the whole list (`depends_on uuid[]`, empty is none), append-only (the guard needs the previous version plus 1, refuses the
  feed itself, a feed twice, a feed not `registered`/`paused` and any cycle, under the advisory lock `amaze_feed_dependencies`;
  `core/steps/dependencies.py` names them first: `dependency_cycle`, `not_registered`, `self_dependency`, 422).
  `GET/POST /api/amaze/feeds/{id}/load-dependencies` (`/dependencies` is 7.23's impact read). Before a fetch-and-load (the daily
  job, Load now, the rerun) each dependency must have a **released** scheduled load received on the feed's business date (the
  date, in the feed's schedule time zone, of the due instant 7.21's matching gives `now`; one-time or no schedule: the
  dependency's latest load released); otherwise nothing is fetched or loaded, no load row is made, one open `dependency_waits`
  row is kept (the guard: one open wait per feed) and the answer is `waiting_on_dependency` ("Waiting for <code> to release data
  for <date>."). The rerun writes no wait and checks the held load's own date. The SLA check (and "Check SLAs now") re-tries
  open waits first: feed row locked, the closure (`dependency_wait_closures`, `dependencies_ready` or `business_date_over`)
  committed, then the job's fetch-and-load. A late breach names the feeds waited on; Monitoring shows amber "Waiting for <codes>".
  `amaze_delete_feed()` (new version) deletes the feed's three kinds of row and refuses (2BP01) a feed another feed's current
  version names; the step answers `has_dependents` (409) naming them. Never work around these checks.
- Phase 7.32b (`docs/plans/phase-7.32b.md`, migration `0050`): a rule checks a column against another feed's released data.
  **No model call.** A rule may declare `references` [(feed_code, element_key)]: the rule proposal's payload key `references`
  (left out when empty, so an agent's payload is unchanged) and `rules.rule_references` (jsonb array); **the one trigger
  changed**, `amaze_require_rule_matches_proposal()`, also compares them. Each reference is the read-only table
  `ref_<feed_code>_<element_key>` (column `value`): the element's distinct, non-empty values in that feed's latest released load,
  read by code (`core/engine/references.py`, `read_references()`), loaded by `Sandbox.load_reference()` (the statement
  `reference_sql()`, values a bind parameter) **before** `lock()`. `check_rule_sql(sql, references)` refuses any `ref_` table a
  rule does not declare (`duckdb.get_table_names`; a text scan when it cannot bind), so an agent's rule reads none. A feed with no
  released load (no such feed, or no value of the element) is the typed `reference_not_released`. `plan_load()`,
  `engine_plan_for()` and `pipeline_plan()` read the references when the load starts; a rule whose reference is not released does
  not run and is a rule error (7.33b) "reference not released: <feed code>" (the load is held); any other load fails on it.
  People only: the template `exists_in_feed` and the "Reads other feeds' data" ticks offer exactly `reference_options()`
  (`core/steps/rule_references.py`: an element the feed maps that a current load dependency's released product has); anything
  else is `ManualItemRefused`. The agent's input is unchanged (the back-test's `declared_references`/`reference_tables` are
  excluded fields). Rule rows add the outcome `reference_not_released`. The generated program gains reference text only for a
  feed with a reference rule (`main(path, refs=...)`, `RULE_REFERENCES`, a missing table logged and held `rule_error`), so
  other feeds' code hashes are unchanged. Never work around these checks. **7.32c** (`docs/plans/phase-7.32c.md`, demo data and a
  test only): in the demo prices the first 80 rows carry the ISIN of the bond with the same number (every ISIN stays unique:
  a repeated ISIN is flagged by the one-row-per-key rule and moves the pinned scores), the other 40 carry none a bond has; with
  the bonds a load dependency the isin rule flags 40 of 120, the first load is held at 65.8 and the second at 56.9
  (`tests/test_demo_reference_rule.py`); the four pinned scores are unchanged.
- Phase 7.30 (`docs/plans/phase-7.30.md`, migration `0046`): **no model call is added.** 0046 adds the onboarding event
  `column_held` to `ck_onboarding_events_event` only; no table and no trigger changed. **Hold:** a cannot-map column held during
  the onboarding (`POST /onboardings/{id}/cannot-map`, action `hold`) is not loaded and blocks neither the mapping step nor
  go-live; the data stewards are told once for each column; `columns_not_loaded()` lists it as `on_hold` ("on hold"). Ignore or
  Request is still allowed on it. It can be decided only during the onboarding; after go-live it is shown as information, with no
  button. `GET /api/amaze/feeds/{id}/mapping-samples` (`core/steps/mapping_samples.py`) is read only: no session is held while
  the file is read, the `Random` is passed in (`os.urandom` in the API), `n` is at most 20, and the typed outcomes are
  `samples_shown`, `no_file`, `column_not_found`. Its values go to the person, never to a model. The rule-rows answer carries
  `distribution` (the failing rows' values of one column: the top 20 by count, plus one `others` count). The UI says "Onboard"
  and "wait period"; step keys and fields (`upload`, `grace_minutes`) are unchanged. `scripts/make_demo_data.py` builds the demo
  workbooks; `tests/test_demo_data_scores.py` pins the trust scores 99.2 / 88.6 / 98.8 / 86.6, and bond v2 reaches 86.6 only with
  the hand-added `lot_size_in_whole_lots` rule. Never work around these checks.
- Phase 7.31c (`docs/plans/phase-7.31c.md`, **no migration, no model call added**): a column with no glossary match is handled
  in the onboarding's **Glossary requests** step only (this supersedes where 7.22 and 7.30 say the mapping step). Mapping shows
  the matched columns and one line counting the others, and no longer waits for them. Glossary requests lists them (Request,
  Ignore, Hold) and cannot complete while one is undecided. `POST /onboardings/{id}/cannot-map` is accepted on `glossary` and
  `mapping`. A Request made on `glossary` queues the step's own job with **no new `entered` event** (earlier items stay listed)
  and wakes the onboarding worker. The step also lists every manual mapping proposal of a requested column, however its element
  was approved; it can be approved, edited or rejected there, by the same roles. Never work around these checks.
- Phase 7.31d (`docs/plans/phase-7.31d.md`, **no migration, no model call**): `scripts/reset_demo.py` (`reset_demo.ps1`,
  `reset_demo.sh`), run with the app stopped, with `DEMO_RESET=yes` and `--yes`, **drops the schema of `DATABASE_URL`**, migrates,
  seeds the glossary and the demo products, and empties the blob, drop and pipeline folders. It refuses a `_test` database and a
  folder that is not the repository's `data/` or under it. It is for the demo only; nothing in the app calls it. It is the one way history is
  removed wholesale: it deletes no row from a live schema and changes no guard.
- Phase 7.33b (`docs/plans/phase-7.33b.md`, migration `0048`, **no model call**): in a **scheduled** load a rule that raises
  `RuleFailed`/`RuleRefused` or runs past `RULE_TIMEOUT_SECONDS` no longer fails the load: `_validated` lists it in the stage
  detail (`rule_errors`), the other rules run, `record_load()` writes the records and one `rule_errors` row per rule (append-only;
  guard: a received scheduled load of the same feed) in the engine's savepoint, and step 15 holds the load whatever its score
  (`HeldConsumersWarned.reason` `rule_error`, the rules named in the notice). Any other load (the go-live test load, the
  pipeline's dry run) still fails on a rule error, so a broken rule never passes go-live. **The one check changed:**
  `amaze_guard_load_certification()` now requires `held_consumers_warned` when the load has a `rule_errors` row and is otherwise
  unchanged (held above the threshold only with a rule error; released with one refused). `amaze_delete_feed()` also deletes
  `rule_errors`. The Exception manager lists one group per rule error (`kind` `rule_error`, `group_key` `rule_error:<key>`,
  "Rule error: <key>. <error>"); Monitoring and the Loads section say "Held: rule error". The fix is a new rule version and a
  go-live, then the existing rerun: `start_rerun()` counts a go-live newer than such a load as resolved. The generated program
  holds with `rule_error` and stops each rule after `RULE_TIMEOUT_SECONDS` (5, `main()` can change it). Never work around these.
- Phase 7.33a (`docs/plans/phase-7.33a.md`, **no migration, no model call, no change to how the engine runs a load**): the
  generated code (`core/engine/codegen.py`) also holds `pipeline/<feed_code>.py` and `pipeline/<feed_code>_spark.py`, filled
  by `core/engine/program.py` from the engine's own statements (staging DDL, load, cast, unreadable-value checks, key policy,
  curated rows, each rule's SQL as stored): code shown = code run. The DuckDB program imports only `duckdb` and the standard
  library; functions `setup`, `curate`, `cast_<column>` (that column's unreadable-value check; the cast is the engine's one
  statement), `duplicate_keys`, `rule_<rule_key>`, `main(path)`; column checks and rules run in parallel, one cursor each;
  each function's error is one `exception_log` row and the others carry on. Like the engine, the staging table follows the
  delivered file's header, and a missing column, an unreadable value or `hold` duplicates hold the file (no rule, no record);
  from 7.33b a failing or timed-out rule holds it too (`rule_error`, records kept). The Spark file is text for deployment only.
  **The code SHA-256 changed for every feed: a feed with a passed pipeline run must run the pipeline again before its next
  go-live.** Existing go-lives still load (`configuration_changed()` compares ids, not the hash); `sql_parse` reads only
  `*.sql`. `tests/test_feed_program.py` proves equivalence with the engine on both demo feeds. Never hand-edit the program.
- Phase 7.36 (`docs/plans/phase-7.36.md`, **no migration, no model call, our runtime scheduler unchanged**): the generated
  code also holds `jobs/<feed_code>.job.json` (format `amaze.job/1`: schedule, load dependencies by feed code, SLA ladders by
  side with recipients by user id and contact id, never an email and no free-text note, the file-name pattern, the program,
  `on_complete` `report`; a one-time feed has no recurrence) and its Azure Data Factory export `adf/<feed_code>/pipeline.json`
  (Check dependencies, Dependencies ready (If Condition, a Fail activity `waiting_on_dependency` with Amaze's message), Run
  feed program (`DatabricksSparkPython`, linked service `AmazeDatabricks`, `dbfs:/amaze/pipeline/<feed_code>_spark.py`),
  Report completion on `Completed`) and `adf/<feed_code>/trigger.json` (a ScheduleTrigger; none for a one-time feed or no
  schedule). Built by `core/engine/scheduling.py` (pure; `code_for_feed()` passes `job_settings()`, the versions in force);
  same input, byte-identical output. A time zone not in `ADF_TIME_ZONES` is the typed `adf_timezone_unknown`: no `adf/`
  file, the feed README says why. **The code SHA-256 changed for every feed, and now also changes with the schedule, the
  dependencies, the SLA or the file pattern: a feed with a passed pipeline run must run the pipeline again before its next
  go-live.** `sql_parse` still reads only `*.sql`. The two Amaze endpoints the pipeline calls (readiness and "Report
  completion") are not built: 7.36b. Nothing is deployed to ADF.
- Phase 7.27 (`docs/plans/phase-7.27.md`, migration `0045`): **Get this data**, the consumer's whole table or a part of it. The one new
  model call is the `QueryBuilderAgent` (A2, approver: the requester who asked, prompt `query_builder.v1`): it returns a `QuerySpec`
  (columns, filters, sort; **no SQL anywhere in its schema**) and `to_proposals()` normalises it (an unknown column, an operator the
  type does not allow or a value that does not cast is dropped and said in `notes`); a phrase the mock cannot map is a note, never a
  filter. The proposal is a `query_spec` (no feed, no requirement; `ck_proposals_names_a_query`); the asker's id is `Field(exclude=True)`
  on the input, so it never reaches the model or the stored input. **Only SQL that `core/engine/query_compile.py` writes runs**: fixed
  fragments chosen by operator and type, every key and value a bind parameter, one SELECT over `standard_records` of a **released**
  load, in a read-only savepoint under `QUERY_TIMEOUT_SECONDS` (`core/steps/query_run.py`; nothing else runs a consumer's query);
  results are paged against the load they ran on; a download over `QUERY_MAX_ROWS` is `too_many_rows`. Entitlement (`core/entitlement`,
  no model) is asked by `product_context()` on **every** call that returns rows, values or a saved query's run, never remembered. A run
  is a row of `query_runs` (append-only, no foreign key, outlives its product), the proposal is approved only after its query ran
  (`edited` when the spec differs); `saved_queries`, `saved_query_versions`, `saved_query_events` are append-only and versioned (Edit is
  a version, Archive is an event and is final); a column that left the product is `columns_removed` and nothing runs until the user
  sends `drop`. Reports have a `usage` block and the audit a row per download. The preview endpoint and page are gone: the CSV and
  Excel downloads are the whole table through the same compiler. Never work around these checks.
- Phase 7.34 (`docs/plans/phase-7.34.md`, migration `0051`): **no model call.** T1: a product's whole table and a query run also
  download as JSON (an array of objects keyed by the column labels; integer and decimal as numbers with their exact digits, boolean
  as true/false, dates as ISO strings, null) and as text (tab-separated, header row, UTF-8; `\\`, `\t`, `\n`, `\r` escaped), through
  `file_response()` in `apps/api/routers/consumer_queries.py`: same compiler, `QUERY_MAX_ROWS`, entitlement, one `query_runs` row
  (kinds `json`, `txt`); the audit and the reports count every kind but `view`. T2: the owner of a saved query creates API keys
  for it (`core/steps/api_keys.py`): `secrets.token_urlsafe(32)`, returned once in `api_key_created` and never again; only its
  SHA-256 is stored. `api_keys` and `api_key_events` (`created`, at most one `revoked`) are append-only, the view
  `api_key_current` gives the state; guards: a key is its saved query owner's, none on an archived one, only the owner writes
  events, `revoked` needs `created`. `GET /api/market/v1/saved-queries/{id}/data?format=json|csv|txt` with `X-Api-Key` (no dev
  identity read): the key is found by its hash and compared with `hmac.compare_digest`; unknown, revoked, missing or a gone user
  is one 401 `key_invalid`; another query's key 403 `not_your_query`; archived 409 `query_archived`; then `runnable()` (shared
  with Run: entitlement asked now as the key's user, `columns_removed` with no `drop`) and one `query_runs` row with `api_key_id`
  (`ck_query_runs_api_key`: only a json, csv or txt delivery of a saved query). Last used is read from `query_runs`. The key is
  never logged, stored, echoed or put in a URL (`tests/test_api_keys.py` scans every table and log record). Downgrade stops while
  a key or a json, txt or API run exists. Never work around these checks.
- Phase 7.35 (`docs/plans/phase-7.35.md`, migration `0052`): a drop-folder file name with a date in it. **No model call.** A
  drop-folder feed's file-name pattern is a person's setting (`backend_team`), never a proposal: `feed_file_patterns`, versioned
  and append-only (the guard needs the previous version plus 1 and a `dropzone` feed; `pattern` NULL is a version with no
  pattern, today's behaviour). Tokens `{yyyy}` `{MM}` `{dd}`, each exactly once, the rest literal; the whole name matches,
  case-insensitively; an impossible date does not match; a file Amaze stored itself (`<stamp>_<safe name>`) is matched after
  the stamp with `_` for what the safe name replaced (`ports/connectors/file_pattern.py`). `GET/POST
  /api/amaze/feeds/{id}/file-pattern` (`core/steps/file_pattern.py`): `file_pattern_shown` (with `not_matching`, the folder
  listed after the read), `file_pattern_saved`, `pattern_unchanged`; 422 `no_date_token`, `token_twice`, `unknown_token`,
  `path_in_pattern`, `not_a_drop_folder`. With a pattern the drop folder takes the matching file with the latest date, then
  the newest on disk, then the name last; others are ignored, never moved. `DropzoneConnector.fetch()` and `stored()` take the
  pattern, so the fetch (daily job, Load now, 7.32a's retried waits through `fetch_plan()`) and the arrived-but-not-loaded
  check (feed page "!", 7.31 SLA) agree. The date is `source_fetches.as_of_date` (a fetched row only; no load trigger changed)
  and shows on Loads through `loads.fetch_id`. Follow-up, not done: the as-of date as the business date for SLAs and 7.32a.
  `amaze_delete_feed()` (new version) deletes the feed's patterns. Never work around these checks.
- Phase 7.31b (`docs/plans/phase-7.31b.md`, migration `0053`): escalation to both sides, Schedule & SLA during onboarding, the
  onboarding summary to stakeholders. **No model call. No message leaves the system:** a send to a contact with no app user is
  a `message_sends` row with channel `external_pending` and its email, never delivered (`NOTIFY_PROVIDER` stays `inapp`).
  `contacts` (append-only; one row per version of a `contact_id`; the guard needs the previous version plus 1; email shape is a
  CHECK; `side` receiver = us, sender = the provider; an optional `user_id` the step checks against Identity, typed
  `unknown_user` 422): Govern -> Contacts, `GET/POST /api/amaze/contacts`, `POST /api/amaze/contacts/{contact_id}` (a new
  version), set by `backend_team`. The 7.31 SLA gains an optional sender ladder (`SlaInput.sender`; a 7.31 body is receiver-only)
  and contacts on a level (`sla_levels.side`, `.contacts`); the 7.31 rules hold per side; `escalation_sends` is unique per breach,
  side and level. **Changed guards:** `amaze_guard_sla_level()` (previous level per side; users or contacts; contacts exist),
  `amaze_guard_escalation_send()` (level n needs n-1 of the same side), `ck_sla_levels_recipients` and
  `ck_escalation_sends_recipients` (users plus contacts), `amaze_valid_step_states()` (nine keys, `schedule` optional),
  `ck_onboarding_sessions_current_step` and `ck_onboarding_events_step` (plus `schedule`), `amaze_delete_feed()` (also
  `message_sends`, `feed_stakeholders`). Users named directly are told in-app exactly as in 7.31 (no `message_sends` row); a
  contact with a user id is told in-app through that user. Monitoring's "open at level n" is the receiver side's. The onboarding
  step `schedule` ("Schedule & SLA", after Rules, before Go-live) has no agent and no job (entered `ready`); its panel is the
  feed page's own (schedule, SLA, load dependencies, file-name pattern, stakeholders: the same endpoints and tables); it is done
  when a schedule exists (`ScheduleNotSet`, typed `schedule_not_set`, 409) and lists what is not set (`StepInputs.not_set`).
  Confirm still writes the schedule (7.21), so an uploaded feed can pass the step at once. A session made before 0053 has no
  `schedule` key and skips the step (`_next_step()` follows the session's own keys; Back never adds it). `decide_go_live()` refuses
  (`schedule_not_set`) a feed whose onboarding has the step not `done`; a feed with no session goes live as before.
  `feed_stakeholders` (append-only, versioned per feed: users of the app, a requester too, and contacts; `backend_team`;
  `GET/POST /api/amaze/feeds/{id}/stakeholders`). On an approved go-live, `decide_go_live()` calls `tell_stakeholders()` in the
  same transaction: subject `Onboarded: <code>`, the completion report's `words` and the link `#/feed/<id>`, one `message_sends`
  row per stakeholder per go-live (unique keys); a rejection sends nothing. Never work around these checks.
- Phase 7.26 (`docs/plans/phase-7.26.md`, migration `0043`): three personas, **no model call added**. The role `exception_manager` and
  the dev user `dev-exceptions` (Eden Exceptions: `exception_manager`, `operations`); `dev-operator` (Olive) keeps the onboarding roles
  and no longer holds `operations`. Propose fixes, a fix by hand, a rerun, the first step of an `exception_fix` (and of an
  exception-group `transformation`: `decide_transformation()` reads the proposal's own first role) need `exception_manager`; a waiver is
  now **exception manager, then the registered owner** (supersedes 7.14's steward; the `data_owner` step and
  `trg_approvals_d_waiver_owner` are unchanged, and a fix proposed before 7.26 still names the steward). A defect's assign, status
  moves, severity and reopen need `exception_manager` (typed outcome `not_exception_manager`, code only: no trigger); raising,
  dismissing and commenting stay open to every backend role. 0043 re-creates `ck_proposals_known_roles`, `ck_approvals_role`,
  `ck_product_grants_known_role` and `ck_proposals_exception_fix` (the old shapes stay valid); no trigger changed. The picker shows
  Operator, Exceptions, User with four-eyes off (every user, Eden too, with it on). The exception managers are told "Waiver decided"
  when someone who is not one decides a fix step (`tell_managers()`). **Migration `0044`** re-creates `ck_reports_subject_role`: each
  exception manager has a daily and a monthly report of their own (all feeds, like a steward's), and a steward's or exception
  manager's decisions block counts the approvals made in that role (`approvals.role`). Audit months are UTC calendar months.
  The backend menu is per persona (`apps/backend-ui/src/navigation.ts`): Olive lands on Onboardings and Eden on Monitoring, the other
  pages under "More"; any other user keeps the full menu. Never work around these checks.
- Phase 7.25 (`docs/plans/phase-7.25.md`, migration `0042`): the defect repository. **No defect is ever raised by an agent**: the one
  new model call is the `DefectDrafterAgent` (A1, `approver_roles ()`, prompt `defect_drafter.v1`), which drafts a title and description
  from the code-made evidence and returns no proposal; a person presses Raise (`POST /api/amaze/defects/draft` writes only its logged
  call row). `defects`, `defect_events` and `defect_dismissals` are append-only and have no foreign key to feeds or products (they
  outlive a deleted feed; `amaze_delete_feed()` is untouched); the current state is the view `defect_current`, derived from the latest
  events; `trg_defect_events_a_guard` is the lifecycle (open, assigned, in progress, fixed, verified, closed; rejected, duplicate and
  won't fix from any open state; reopened from fixed, verified or closed) and the one open defect per `(source_kind, source_ref)`.
  Steps: `core/steps/defect_sources.py` (the evidence of each source, by code), `defects.py` (raise, assign, move, comment, severity,
  reopen; typed outcomes; notices once to the owner and the assignee), `defect_draft.py`, `defect_suggestions.py` (referred groups,
  patterns, 2+ missed deliveries in 7 days, a rule failing 3+ loads in a row; hidden while open or dismissed for its marker),
  `defect_page.py` (list, detail, SLA from `DEFECT_SLA_DAYS_*`, "next load passed", "recurred", counts for Monitoring, the overview and
  reports). Lock order: advisory locks only, the source lock then the defect lock. Open defects are shown by Monitoring and the
  overview and never change a feed's severity. Never work around the trigger; reopen, never edit.
- Phase 7.24 (`docs/plans/phase-7.24.md`, **no migration**): **no model call is added.** `core/steps/exception_manager.py`
  (`GET /api/amaze/exceptions`: one row per exception group of every held scheduled load; status `open`, `fix_proposed`,
  `waiting_owner`, `referred_to_provider`, `resolved`, `rerun_held`, `rerun_released` from `group_status()`; typed `exceptions_found`,
  `no_exceptions`, `feed_not_found`) and `monitoring.py` (`GET /api/amaze/monitoring?date=`: one row per registered feed, the
  severity in the one function `severity_of()`; typed `monitoring_shown`, `no_registered_feeds`, `date_in_future`) only read. The
  Exception manager's actions are the feed page's own endpoints (propose, bulk decision, rerun) called once per load by the page:
  there is no server bulk endpoint and no new write, and the approver rules stay the server's. Both pages are
  Overview -> Monitoring and Operate -> Exception manager; `#/feed/<id>/<section>` is the deep link. The severity fills are
  `sev*` tokens in `theme.ts` (both apps byte-identical). Never turn a page's button into the check.
- Phase 7.23 (`docs/plans/phase-7.23.md`, migration `0041`): **no model call anywhere.** `core/steps/impact.py` (dependencies of a
  feed or an element), `impact_of.py` (the impact of a pending change: product columns, consumers, severity `breaking`,
  `changed` or `informational`; typed `impact_found`, `no_impact`, `impact_target_not_found`) and `POST /api/amaze/impact` only
  read. The Impact panel above an approve button is advisory: the tick "I have seen the impact" is the browser's, no approval rule
  changed. `impact_records` (0041) is append-only with **no foreign key**: it outlives its feed, `amaze_delete_feed()` is untouched,
  and its unique `change_key` (kind, what the change came from, feed) is what makes "one notice per change per consumer" true.
  `core/steps/impact_notices.py` records and tells: read the impact **before** the change is applied, call `settle_impact()` after
  the approval, in the same transaction; a rejection never calls it; only `changed` and `breaking` page anyone. Hooks:
  `decide_proposal()` (drift action, mapping, go-live), the glossary file decision, `POST .../schedule`, pause, delete, a held load
  (`s15_certify`) and a missing delivery (`deliveries`). A consumer of a held load is told by the product's name instead of
  "Load held: <feed code>". Consumers are the requesters of requirements selecting the feed and users with a current grant (the
  product's owner and role holders are not). Upload overlap (`core/steps/overlap.py`, `POST /uploads/{id}/overlap`) never blocks;
  confirm may carry `overlap` ("continue"), written as the onboarding event `overlap_choice`. Never work around these checks.
- Phase 7.36c (`docs/plans/phase-7.36c.md`, **no migration, no model call**): Accept on a `profile_summary` item
  (`decide_summary()`, the item decision route) writes the person's `pre_accepted` event only; the summary stays pending and
  `sign_off()` decides it at Approve & next. A new kind in `STEP_KINDS` needs a decision path
  (`tests/test_onboarding_item_decisions.py`).
- Phase 7.36d (`docs/plans/phase-7.36d.md`, migration `0054`: the status CHECK only, **no model call**): an onboarding's status
  may be `rejected`. Only `sign_off()` sets it, in the rejected sign-off's own transaction (Reject on the summary with a note,
  Approve & next of an accepted rejecting summary, or the feed page's sign-off); it discards the onboarding's job. A rejected
  onboarding takes no action: `OnboardingRejected` (409 `onboarding_rejected`) from `_locked()` and `refuse_rejected()`; a new
  onboarding action must go through one of them. Never work around this.
- Phase 7.37a (`docs/plans/phase-7.37a.md`, migration `0055`): the security master from one Bloomberg feed, equity only.
  **No model call in mastering**: deterministic code, like step 13. `fixtures/masters/Bloomberg_SM_Feed.csv` is Bhupen's
  skeleton; `fixtures/masters/bbg_sections.json` is built from it by `core/steps/master_sections.py` (printed by
  `scripts/make_bbg_sections.py`, never edited by hand): sections A -> `security_xref`, B C D -> `security_master`, E ->
  `security_equity`, J -> `security_issuer` (F to I out), 69 unique columns (a mnemonic in two sections is one column, written
  to both tables), and `elements`: the glossary element each column is read by (the mnemonic in lower case, except `ID_ISIN`
  -> `isin`, `ID_CUSIP` -> `cusip`). The seed glossary has 97 elements (33 + 64 Bloomberg; `issuer_name` gave its alias
  `issuer` to the new `issuer`: the bond file's ISSUER maps there, rule `issuer_present`); the mapping evaluator reads its own
  frozen copy, `fixtures/gold/glossary_v1.json` (never change it to fit a score). A feed's master source is a person's
  setting (`backend_team`; `GET/POST /api/amaze/feeds/{id}/master-source`; feed page Schedule section and the Schedule & SLA
  step): `feed_master_sources`, versioned and append-only, kind `security_master` and provider `bloomberg` or both NULL, one
  current source per kind and provider (`master_source_exists`, 409; the guard too, under the advisory lock
  `amaze_master_sources`). `DailyFetch._run_received()` calls `_master()` **after** the commit that released a load, in its
  own transaction (`core/steps/mastering.py`, `master_load()`): locks the feed row, then the advisory lock
  `amaze_security_master`; reads the load's `standard_records` by element; one internal ID per FIGI (`ID_BB_GLOBAL`) from
  `security_internal_id_seq` (`AMZ` + six digits, asked by the repository); xref rows only for new or changed section A
  values; one version per security and table only when that table's values changed; `security_events`
  `not_in_latest_load` / `in_latest_load`, never a delete; one `mastering_runs` row per load (unique). The same FIGI twice is
  `mastering_failed` (nothing else written, the backend team told, the load stays released); an unexpected error is recorded
  the same way by `record_mastering_failure()`. Every master row names a released load of its own feed; versions and fields
  are checked by the guards (0055 holds its own copy of each table's mnemonics). All eight tables are deleted by
  `amaze_delete_feed()` (new version); the downgrade stops while a row exists. Masters -> Security master
  (`GET /api/amaze/masters/securities?q=`, `/securities/{internal_id}`, `core/steps/masters_page.py`): read only, every
  backend role. Matching on other identifiers is 7.37b. The grown glossary changed the D8 file's onboarding (owner's
  decision): COUNTRY is covered by `country`, SHORTNAME is an alias of `short_name`, TICKER_NAME is left to the steward
  (`ticker` or `name`; the demo story picks `ticker`). Never work around these checks.
- Phase 7.37b (`docs/plans/phase-7.37b.md`, migration `0056`): a security is recognised by any identifier. **No model call in
  mastering or matching.** T0: ten Bloomberg columns read a seed element (`REUSED` in `core/steps/master_sections.py`;
  eight through the mnemonic as an alias of `figi`, `sedol`, `issuer_lei`, `exchange_mic`, `instrument_type`, `asset_class`,
  `currency`, `price_currency`); the seed glossary has **89** elements; the provider id `ID_BB_GLOBAL` is read by `figi`.
  `core/steps/identifiers.py` checks ISIN, CUSIP, SEDOL1/2 and LEI check digits and the FIGI shape; an invalid value is kept
  in `security_xref` with `invalid_reason` and never matched. Matching (`core/steps/mastering.py`, `Index`): (1) the
  provider's own id, as delivered; then, valid values only, (2) a current xref FIGI, (3) ISIN with `ID_MIC_PRIM_EXCH`,
  (4) SEDOL1, (5) CUSIP with `COUNTRY`. All steps run: one internal ID named by every step that found one decides; a step
  naming two, two steps naming different ones, or a security another record of the load already took, is a
  `match_conflicts` row (the record, `pointed`, `options`, `new_allowed`), not mastered, while the rest of the load masters;
  the securities it names are not marked gone. A recognised record adds its identifiers (a new FIGI included) to the
  security's xref; `provider_id` stays the first FIGI. Masters -> Match conflicts (`core/steps/match_conflicts.py`,
  `GET /api/amaze/masters/conflicts`, `POST .../conflicts/{id}/decision`, `backend_team`): Same as <option> or New security
  (only while the record's FIGI is no security's), once (`match_conflict_decisions`, unique per conflict; the guard checks the
  choice); the record is mastered as of its load by `write_records()`. Locks: the feed row, then `amaze_security_master`.
  Both tables are append-only and deleted with their feed; the downgrade stops while a conflict or an invalid mark exists.
  Olive's and Eden's menus show the Masters group. Never work around these checks.
- Phase 7.37c (`docs/plans/phase-7.37c.md`, migration `0057`): a second provider kept as its own copy; one gold copy built
  from a person's hierarchy. **No model call in mastering, matching or the gold copy.** `scripts/make_demo_data.py`
  (`make_rft()`) builds `SYN_RFT_Security_Master_v1.csv` and its manifest from Bloomberg v1; the committed reference in
  `fixtures/masters/` is compared byte for byte (`-text` in `.gitattributes`: the csv module's CRLF). Its columns read the
  Bloomberg file's element of the same concept (nine through a new alias on a Bloomberg element; AS_OF_DATE reads
  `price_date`); `ric`, `perm_id`, `issuer_perm_id`, `trbc_economic_sector`, `trbc_industry` are new: the seed has **94**
  elements. Providers `bloomberg` and `refinitiv` (`master_sections.PROVIDERS`; 0057 re-created
  `ck_feed_master_sources_kind_and_provider` and `ck_securities_provider`); `securities` stays the one register of internal
  IDs. Mastering a Refinitiv load uses 7.37b's matching with step 1 PERM_ID (`PROVIDER_IDS`); the index holds both
  providers' identifiers. **Bloomberg's copy is the 7.37a tables, unchanged; Refinitiv's is `security_source_values`**
  (append-only, a version per security and element when the value changes, a null version when it becomes blank,
  `invalid_reason` for a checked identifier; provider `refinitiv` only). Refinitiv writes no `security_events`. A conflict's
  provider is its feed's latest named master source; deciding a Refinitiv one writes Refinitiv's copy. `gold_hierarchies`
  (append-only, one global sequence; 0057 writes version 1: Bloomberg then Refinitiv, `eqy_sh_out` and
  `eqy_free_float_pct` Refinitiv first; the guard takes `amaze_gold_hierarchy` and checks the version, known providers,
  none twice, glossary elements) is a person's setting (`backend_team`, `GET/POST /api/amaze/masters/gold-rules`:
  `gold_rules_shown`, `gold_rules_saved`, `gold_rules_unchanged`; 422 `unknown_element`, `unknown_provider`,
  `duplicate_provider`). `core/steps/gold_copy.py: recompute_gold()` runs inside each mastering run (its securities), after
  a conflict decision, after a new hierarchy version (all) and after a feed delete (the others it touched): per element the
  first provider in the override (else default) order with a non-blank, valid value wins; `security_gold` (append-only,
  guard: a released load of its feed) gets a row only when the gold value changes or the row's provider no longer holds
  it or left the order (providers that agree write nothing). Lock order: the feed row, `amaze_security_master`, then
  `amaze_gold_hierarchy`. `amaze_delete_feed()` (new version) refuses (`2BP01`, step: `has_dependents`) a feed whose
  securities another feed's master rows name, and deletes the feed's source values and gold rows. Masters: the list's
  Providers (B, R, B+R) and `?disagree=true`; a security's **Gold copy** view; **Gold copy rules** (`#/gold-rules`). Never
  work around these checks.
- Phase 7.37d (`docs/plans/phase-7.37d.md`, **no migration, no model call**): "today" is `core.clock.utc_today()` (the UTC
  day; hypercare dates use it), never `date.today()` or a zone-less `datetime.now()` (`tests/test_one_clock.py` scans
  `core`, `apps/api`, `ports`, `agents`). A business date in a schedule's zone is an aware instant `.astimezone(zone)`. 7.32a
  is unchanged: for a daily 06:30 UTC feed the business date moves to the next day at 18:30 UTC, so a test of a dependency or
  a business date sets the job's clock and never reads the wall clock.
- Phase 7.39 (`docs/plans/phase-7.39.md`, migration `0059`): **Events have SLAs and SLAs have escalation.**
  Govern -> Teams is versioned master data. Pick the most specific event per signal; a release is logged only.
  Configure the feed's event ladders by side and team; state the business impact from level 2. A breach keeps its
  configuration version. Record the team version reached on each channel. Only in-app notices are delivered; email
  and SMS are recorded `not_sent`, never dispatched. Monitoring uses the same impact and on-call line as the notice.
  The old request shape is converted, not discarded. No model call. See section 4 of the plan for guards and downgrade.
- Phase 7.40 (`docs/plans/phase-7.40.md`, migration `0060`, **no model call**): **Run timeline, benchmarks, the on-call
  view, dependencies both ways.** A load's timeline (`GET /api/amaze/loads/{id}/timeline`) is read from each event's own
  record; the only two times that had none are written to `run_events` (append-only; `arrival_checked` by
  `record_arrival`, `dependent_told` when a dependent's gate passes or its wait is closed ready; guard
  `trg_run_events_a_guard`; deleted with the feed by `amaze_delete_feed()`, new version). The Runs section computes
  average, 90th percentile (nearest rank), slowest and latest over the last 30 scheduled loads; no table. Monitoring's
  on-call panel reads `sla_event_types.next_step` (seeded by 0060, NOT NULL) and the breach's own SLA version for the
  current level, its teams and the next level. Runs before (`POST .../load-successors`) writes a new version of each
  successor added or removed, in one transaction, after checking the whole new graph; one refusal writes nothing.
- Phase 7.41 (`docs/plans/phase-7.41.md`, migration `0061`, **no model call**): **External job nodes.** A feed may depend on
  an external job (`external_jobs`: versioned master data keyed by `job_id`, the code fixed per job, an owner team).
  The job reports through `POST /api/external/jobs/{code}/runs` with `X-Amaze-Service-Key`. The key is
  `EXTERNAL_JOB_SERVICE_KEY` via the Secrets port, checked only by `apps/api/service_auth.py` with
  `hmac.compare_digest`; it is never logged or returned. Reports go in `external_job_runs` (append-only); finished is
  final for a job and date. Readiness is a finished report for the feed's business date; a one-time feed uses the
  latest report. The wait writes `waiting_on_jobs`. A finished report retries the dependents' waits through
  `retry_waits` via `Scheduler.run_soon`. A report is not a proposal. Jobs are not exported to ADF (7.36b).
- Phase 7.38 (`docs/plans/phase-7.38.md`, migration `0058`): **Describe a rule in words**, at the onboarding's Rules step
  only (owner's decision; Add rule on a live feed's page is a logged follow-up). Agents propose, people decide, code writes
  the SQL. The one new model call is the `RuleBuilderAgent` (A2, approver `data_steward`, prompt `rule_builder.v1`): words and
  the feed's own mapped elements (sample values only with `SEND_SAMPLE_VALUES`; references only `reference_options()`) to a
  `RuleSpec` (`core/domain/rule_spec.py`: the condition a GOOD row meets, `all` or `any`; `value` with 7.27's operators per
  type plus `multiple_of`, `compare` two columns of one type, `one_row_per`, `exists_in` a 7.32b reference; null policy: an
  empty value passes every condition but `is_null`/`not_null`), a key and a description, **no SQL anywhere in its schema**;
  `to_proposals()` drops what does not compile and says it in the notes. The proposal is a `rule_spec` (no feed column; payload
  `feed_id`, `feed_code`, `asked_by`, `spec`; `ck_proposals_names_a_rule_spec`), decided only by its asker (`own_spec()`,
  `not_your_rule_spec`): approved when the rule is added (note `edited` when the chips changed), rejected `abandoned` on
  Cancel or a new Build. **Only `core/engine/rule_compile.py` writes a described rule's SQL**: one `SELECT _row FROM curated
  WHERE ...` of fixed fragments by kind, operator and type, identifiers through `quoted()`, values checked by 7.27's casts and
  written as literals (text through `literal()`; a control character is `bad_value`). A chip edit is compiled by code with no
  model call. Preview affected rows (`core/steps/rule_describe.py`) reads, ends the transaction, runs 7.20's `draft_rows()` on
  the latest fetched file, then writes one `rule_previews` row (append-only; guard `amaze_guard_rule_preview()`: a pending
  `rule_spec` of the feed, its asker, a fetched file of the feed, `sql_sha256` of `sql`; deleted with the feed by
  `amaze_delete_feed()`, new version). Add item (`ManualRule` with `spec` and `built_from`, no `sql`) is refused
  `preview_required` unless the latest preview is the caller's, has exactly the compiled SQL and ran on the feed's current
  latest file; checked before the back-test and again under the lock (`_described_payload()`); then stored as today's manual
  rules (`check_manual_rule()`, steward then checker), the payload adding `spec`, `spec_edited`, `built_from` (left out
  otherwise). Every write of Describe it starts with `lock_onboarding()` (the build's `before_write`, the preview's write,
  abandon; the routes are `/api/amaze/onboardings/{id}/rule-specs...`, Rules step only). 0058 changed `ck_proposals_kind` and `amaze_delete_feed()` only. The program and the ADF export are unchanged
  (`tests/test_rule_describe_program.py`). Never work around these checks.
- From `0028` (phase 7.12, T7, `docs/plans/phase-7.12.md`): a proposal is made by an agent (`origin = 'agent'`, a `proposal_log_id`, no `author`) or by a person (`origin = 'manual'`, an `author`, no `proposal_log_id`). Never write a made-up `proposal_log` row for a manual item: no model was called (rule 4 logs model calls). A person adds only glossary, mapping, transformation and rule items (`add_item()` in `core/steps/onboarding.py`, `POST /api/amaze/onboardings/{id}/items`); a go-live note is an edit of the review summary's `notes`. A manual mapping may name any existing glossary element, and a column may be left out (`excluded`: an approved proposal and no mappings row, so it is not loaded). A manual or edited rule is back-tested by `check_manual_rule()` (the agent's own back-test code) before it is written, with no connection held; a failure is `ManualRuleRefused`, 422. Never work around these checks.
- A glossary builder run is a `glossary_runs` row (one active run per feed), queued in the same transaction as the registration or the steward's request, and run by the worker in `apps/api/jobs.py` with a lease (`GLOSSARY_RUN_LEASE_SECONDS`); an answer that arrives after its lease was taken again is discarded (logged, not used). No agent input holds the whole glossary: each column or term gets at most 10 candidate elements (`core/steps/candidates.py`); a test enforces this.
- Step 02 reads the file only through `BlobStore.get()` and runs DuckDB with no database connection held, like a model call: read, end the transaction, profile, lock, check again, write.
- No database connection is held during a model call. Every agent-backed step follows one pattern: (1) a read-only `*_input()` builds the agent's input and checks the status; (2) the API ends that read transaction (`Agent.run()` refuses a session still in one with `SessionInTransaction`; one-session chains for step tests live in `tests/step_chains.py`, never in `core/`); (3) `Agent.run(..., before_write=...)` calls the model; (4) in `before_write` the step locks the row and checks its status again; (5) only then are the log row, the proposals and the status change written, in one transaction. `Agent.run()` commits the call's `proposal_log` row in its own short transaction right after the call, before the request writes anything; a change during the call gives 409 and a second, append-only row in `proposal_log_discards` pointing at it, with no proposal. Every answered model call has exactly one call row. `tests/test_concurrency.py` checks `pool.checkedout() == 0` during every call. The source fetch (S4) follows the same read / end transaction / call / lock / write pattern.
- Rules 1 and 7 are also enforced by the database: append-only tables refuse UPDATE, DELETE and TRUNCATE, and `mappings`, `rules` and non-seed `glossary_elements` rows need an approved proposal of the matching kind. From `0014`, a sign-off needs its decided `profile_summary` proposal (approved when the person's outcome is the recommended one, rejected when it differs), a registration needs the feed's latest accepting sign-off, and `feeds.stage` changes only candidate → registered (with a registration) or candidate → rejected (with a rejected sign-off); tests make such feeds with `tests/onboarded.py`. From `0016`, a mapping must match its approved proposal (the column, one of its candidates, a registered feed) and a non-seed glossary element must be one of its proposal's options; a feed column has at most one pending glossary or mapping proposal; tests write configuration with `tests/configured.py`. From `0017`, a glossary or mapping proposal has a feed and names its column (a non-blank string), an alias row adds an alias the element does not have yet, and a new glossary run names a profile of its own, registered feed. Never work around these triggers; add a new version instead.
- At the end of each phase, append any UI polish items found to `docs/ui-polish.md` (one line each: screen, issue, proposed fix). Do not fix them unless asked; phase 7.5 does.
- Edit files only with the file tools (Read, Edit, Write). Never rewrite or patch files through PowerShell, sed or other shell commands.
- When an Azure detail is needed, add it to the stub and to `.env.example`, never to business logic.
- Do not add features beyond the current phase in `BUILD_PLAN.md`.

## graphify

If graphify-out/ exists, query it (`graphify query "<question>"`) before broad searches.
