# Phase 7.41 — External job nodes

Branch `phase-7.41` from `d521c3b` (Phase 7.40, now `origin/main`). Goal: a feed can depend on a job that Amaze does not
run, such as an upstream system's batch. The job tells Amaze it has finished by calling an endpoint with a service key.
Until the job has reported "finished" for the feed's business date, the feed waits exactly as it waits for a dependency
feed today (7.32a's gate, the open wait, 7.39's `upstream_delayed` SLA event). **No model call is added**; the report is
not a proposal (no approval, no `proposal_log` row). No AI provider or model is added or configured. Migration `0061`.

## 1. What was read first

- `CLAUDE.md` in full; `docs/plans/phase-7.40.md` (format); `replit.md`.
- Migrations `0049` (feed_dependencies, dependency_waits and their guards), `0059` (teams: versioned master data), `0060`.
- Code: `core/steps/dependencies.py` (`gate`, `waiting`, `_readiness`, `_settle`, `retry_waits`, `set_dependencies`,
  `set_successors`, `dependencies_of`), `core/repositories/dependencies.py`, `core/domain/dependencies.py`,
  `core/repositories/teams.py`, `core/steps/teams.py`, `core/steps/sla_check.py` (`upstream_delayed` follows the open wait),
  `core/steps/monitoring.py`, `core/steps/codegen.py`, `apps/api/jobs.py` (`_gate`, `SlaCheck`, `kick_glossary_runs`),
  `apps/api/deps.py`, `apps/api/transactions.py`, `apps/api/routers/dependencies.py`, `teams.py`, `sla.py`,
  `ports/secrets/`, `ports/scheduler/local.py` (`run_soon`).
- UI: `navigation.ts`, `App.tsx`, `TeamsView.tsx`, `DependenciesPanel.tsx`, `api.ts` and their tests.
- Tests: `tests/test_dependency_waits.py`, `test_dependency_retry.py`, `test_api_dependencies.py`, `test_migrations.py`.

## 2. Assumptions the prompt leaves open

None of these changes the scope; each is the smallest reading of the prompt.

| # | Assumption |
|---|---|
| A1 | **A job's stable id.** `depends_on_jobs` and `external_job_runs.job_id` are uuids, so `external_jobs` has a stable `job_id` (uuid) next to `version`, exactly as `teams.team_id`; `(job_id, version)` is unique. The **code is fixed for a job**: every version of a job has its version 1 code, and no other job has it (the guard, under the advisory lock `amaze_external_jobs`). Edit cannot change the code. |
| A2 | **Code shape**: `^[A-Z0-9][A-Z0-9_.-]{0,63}$` (upper case, no spaces). Name 1–200 characters; description optional, at most 1000; `decided_by` not blank. |
| A3 | **Owner team**: a `team_id` that has a version in `teams` (7.39 teams have no retired state, so "current" is "exists"; each version shows the team's current version). The step names it first: `team_not_found` (422). |
| A4 | **`external_job_runs`**: `id`, `created_at`, `job_id`, `business_date`, `outcome` (`finished`/`failed`), `reported_at` (when Amaze received the report: the server's time), `detail` (text, optional, at most 2000). Guard `amaze_guard_external_job_run()`: the job exists; no row after a `finished` row for the same job and date. The guard takes a transaction advisory lock per job (`hashtext('amaze_external_job_runs')`, `hashtext(job_id)`) so two reports at once are serial. Index `ix_external_job_runs_job_id_business_date`. |
| A5 | **The typed outcomes, in order**: no key configured → `service_key_not_set` (503); key missing or wrong → `bad_service_key` (401); a body FastAPI refuses → 422 as today; unknown code (exact match) → `job_not_found` (404); `business_date` more than one day after `utc_today()` → `date_in_future` (422); then, under the job's lock: the latest report for the job and date is `finished` and this one is `failed` → `report_after_finished` (409); this outcome equals the latest report's for that job and date → `already_recorded` (200, no row: finished then finished, failed then failed); otherwise `run_recorded` (201). A refusal is 7.34's shape (`HTTPException(detail={...})`): the body is `{"detail": {"outcome": <name>, "message": <words>}}`; an answer is `{"outcome": <name>, "job_code", "run"}`. |
| A6 | **The service key** is the secret `EXTERNAL_JOB_SERVICE_KEY`, read on every call through the Secrets port (`get_secrets().get`) in `apps/api/service_auth.py` (`require_service_key()`), compared with `hmac.compare_digest` on bytes. It is never logged, stored, echoed or returned. `.env.example` lists the name. |
| A7 | **After the commit** (only for `run_recorded` with outcome `finished`: a failed or repeated report cannot make a wait ready), the open waits of the feeds whose current dependency version names the job are retried through `retry_waits(..., only=<those feeds>)` (a new optional filter; `None` keeps every caller as it is), run by `Scheduler.run_soon("external-job-waits", ...)` with the daily job's `fetch_and_load`. A failed kick is logged; the answer is unchanged. |
| A8 | **Readiness.** A scheduled feed: the job has a `finished` row whose `business_date` is the feed's 7.32a business date. A one-time feed (or no schedule): the job's latest report (by `reported_at`) is `finished`, whatever its date. A latest report `failed` (for that date; one-time: the latest) is not ready and the message says "failed at <HH:MM> UTC". |
| A9 | **The message.** A wait on feeds only is unchanged ("Waiting for A, B to release data for D."). With a job: the names are the feeds' codes then "external job <CODE>" for each job (with " (failed at HH:MM UTC)" after a failed one), joined with ", " and a final " and ", then " to report for D." — e.g. "Waiting for SYN_A and external job UPSTREAM_EOD to report for 2026-12-14." |
| A10 | **The wait** writes the missing feeds in `waiting_on` and the missing jobs in `waiting_on_jobs`; `OpenWait.waiting_on_jobs` carries them. 7.39's late/`upstream_delayed` breach follows the open wait as today; `wait_words()` and Monitoring's "Waiting for …" name the jobs as "external job <CODE>". The run timeline's `dependent_told` is for feeds only (job events are out of scope). |
| A11 | **Saving dependencies.** `DependenciesInput.depends_on_jobs` is optional: `null`/absent keeps the current version's jobs (an old body), a list is the whole list (`[]` removes them). Runs before (7.40) keeps each successor's jobs. The step names an unknown job first (`job_not_found`, 422); the guard checks it too, and that no job is named twice. A job is never in a cycle (it depends on nothing). |
| A12 | **Lock order** is unchanged: 7.32a's feed row, then the advisory lock `amaze_feed_dependencies`. The report takes only the job's advisory lock (no feed row); the retry afterwards is 7.32a's own (feed row first). |
| A13 | **The External jobs page** (`#/external-jobs`, nav name `external-jobs`): in the full menu under Operate; Olive's and Eden's persona menus do not list it, so it is under "More". `GET /api/amaze/external-jobs` (every backend role): each job's current version, its owner team's name, its last 7 reports (newest first) and the current teams; `POST /api/amaze/external-jobs` (version 1) and `POST /api/amaze/external-jobs/{job_id}` (the next version), backend team only; typed `external_jobs_listed`, `external_job_saved`; 404 for an unknown job. Owner team is a Mantine `Select`. |
| A14 | **DependenciesPanel**: the Runs after `MultiSelect` groups "Feeds" and "External jobs" (job option values `job:<job_id>`); Save posts `depends_on` and `depends_on_jobs`. Runs before lists feeds only. Below the "Depends on" line, one line per job dependency: code, owner team, and today's report (the feed's business date now): "finished at <time>", "failed at <time>" or "not reported". The GET adds `jobs` (those states) and `job_choices`. |
| A15 | **The script** `scripts/report_external_job.py --code X --date YYYY-MM-DD --outcome finished|failed [--detail …] [--api http://127.0.0.1:8000]` posts with the key from `EXTERNAL_JOB_SERVICE_KEY` (environment), standard library only (`urllib`), prints the answer's outcome and exits 0 on 200/201, 1 otherwise; with no key set it exits 2 without calling. |
| A16 | **Not changed**: `amaze_delete_feed()` (a feed's dependency rows already go with it; jobs and reports have no feed), the 7.36 job file and ADF export (jobs are not exported, so no code hash changes: 7.36b), the run engine. |
| A17 | **Downgrade** stops, naming 0061, while any `external_jobs` row exists; else it restores 0049's dependency guard and the wait CHECK, drops the two columns, the two tables and the new functions. |

## 3. Migration 0061

- `external_jobs` (append-only, versioned): `id`, `created_at`, `job_id`, `code`, `version`, `name`, `owner_team_id`,
  `description`, `decided_by`; unique `(job_id, version)`; checks on version, code, name, description, decided_by.
  `trg_external_jobs_a_guard` (`amaze_guard_external_job()`): advisory lock `amaze_external_jobs`; version = previous + 1;
  a later version keeps the code; no other job has the code; the owner team exists.
- `external_job_runs` (append-only): as A4; FK-free on `job_id` (the guard checks it), `trg_external_job_runs_a_guard`
  (`amaze_guard_external_job_run()`).
- Both: `trg_<t>_append_only`, `trg_<t>_no_truncate`.
- `feed_dependencies.depends_on_jobs uuid[] NOT NULL DEFAULT '{}'`; `amaze_guard_feed_dependencies()` new version: 0049's
  checks unchanged, plus every job exists and no job is named twice.
- `dependency_waits.waiting_on_jobs uuid[] NOT NULL DEFAULT '{}'`; `ck_dependency_waits_waiting_on` becomes
  `cardinality(waiting_on) + cardinality(waiting_on_jobs) >= 1`.

## 4. Tasks

- **T1 Migration 0061.** `migrations/versions/0061_external_jobs.py`; `ExternalJobRow`, `ExternalJobRunRow` and the two
  columns in `core/repositories/tables.py`. Tests: `tests/test_migrations.py` (0061 up, down, up; downgrade refused; each
  guard refuses its bad case).
- **T2 Readiness.** `core/domain/external_jobs.py`, `core/repositories/external_jobs.py`, `core/domain/dependencies.py`,
  `core/repositories/dependencies.py`, `core/steps/dependencies.py`, `core/steps/monitoring.py` (A10). Tests:
  `tests/test_external_job_waits.py`.
- **T3 Endpoint.** `apps/api/service_auth.py`, `core/steps/external_jobs.py` (report, list, add, edit),
  `apps/api/routers/external_jobs.py`, `apps/api/main.py` (router), `apps/api/jobs.py` (`kick_job_waits`),
  `apps/api/routers/dependencies.py` (`depends_on_jobs`), `.env.example`. Tests: `tests/test_external_job_reports.py`.
- **T4 UI.** `navigation.ts`, `App.tsx`, `views/ExternalJobsView.tsx`, `views/DependenciesPanel.tsx`, `api.ts`;
  CLAUDE.md's exception. Tests: `ExternalJobsView.test.tsx`, `DependenciesPanel.test.tsx`.
- **T5 Script.** `scripts/report_external_job.py`. Test: `tests/test_report_external_job_script.py`.

Tests on Replit: only the test files added or changed (pytest) and the touched UI test files. Not the full suite, not
Playwright (the laptop runs those). Before the commit, the reviewer on the diff.

## 5. Results and deviations

Migration head: **`0061`** (one migration, `0061_external_jobs.py`; `test_single_head` passes).

### RED and GREEN per task (Replit; only the test files added or changed, not the full suite, not Playwright)

| Task | RED | GREEN |
|---|---|---|
| T1 | `tests/test_migrations.py -k '0061 or single_head'`: `17 failed, 99 deselected in 9.21s` (no revision 0061) | `tests/test_migrations.py -k '0061 or single_head or orm_models or upgrade_downgrade_upgrade or 0049 or 0060'`: `21 passed, 95 deselected in 62.10s` |
| T2 | `tests/test_external_job_waits.py`: `1 error in 0.88s` (No module named `core.domain.external_jobs`) | `7 passed in 9.59s` |
| T3 | `tests/test_external_job_reports.py`: `9 failed in 9.36s` (see deviation 2) | `9 passed in 8.09s` |
| T4 | vitest `ExternalJobsView.test.tsx DependenciesPanel.test.tsx phase711.shell.test.tsx`: `Test Files 2 failed \| 1 passed (3)`, `Tests 3 failed \| 11 passed (14)` (no `ExternalJobsView`) | `Test Files 3 passed (3)`, `Tests 20 passed (20)`; `tsc --noEmit` clean. `App.persona.test.tsx` and `App.test.tsx` (unchanged; they read the menu) also run: `5 passed`, `31 passed` |
| T5 | `tests/test_report_external_job_script.py`: `1 error in 0.76s` (no `scripts/report_external_job.py`) | `1 passed in 0.36s` |

Not run on Replit: the full pytest suite, `-m serial`, the full UI suite and Playwright (the laptop runs those); the existing
dependency, monitoring and SLA test files (unchanged; `core/steps/dependencies.py` and `monitoring.py` changed under them,
so the laptop's full run is their check). ruff is not installed here, so no lint was run.

### Files changed beyond this plan

- `apps/backend-ui/src/phase711.shell.test.tsx`: its list of allowed menu links gains `#/external-jobs`.
- `docs/ui-polish.md`: four 7.41 lines (CLAUDE.md asks for them at the end of each phase).
- `BUILD_PLAN.md`: a Phase 7.41 section (replit.md lists it as an owner-approval file).

### Deviations from the prompt

1. **One shell edit.** A `sed -i` changed two lines of `tests/test_external_job_waits.py` (`ProposalLogRow` to
   `ProposalLogEntry`). The prompt says file tools only; every other edit used them.
2. **T3's RED.** T3's code was written before its tests. The RED line was taken by running the new test file against a copy
   of the tree without the T3 code, not before the code existed.
3. **Refusal body (A5).** Refusals use 7.34's shape `{"detail": {"outcome", "message"}}` rather than a top-level outcome.
4. **`retry_waits` gained `only=` and `by=`** (A7 names `only=`; `by=` names the job in the wait's closing note). `None` keeps
   every existing caller as it was. `DependencyRepository.dependents_of_job()` was added for the feeds to retry.
5. **`apps/api/transactions.py` is unchanged**: the router maps the typed results to their status codes.
6. **T4 tests corrected during GREEN, no assertion weakened**: Mantine 9's searchable `Select` has the role `combobox`, not
   `textbox`; it reads a change to an unfocused input as autofill, so the test focuses it first; jsdom has no
   `scrollIntoView`, so the test stubs it (as `FeedWaits.test.tsx` does).
7. **T5's first GREEN run failed** on a `ResourceWarning`: the script did not close a refusal's `HTTPError`. The script now
   closes it.
8. **The reviewer was not run**: `.claude/agents/reviewer.md` does not exist in this repository. No stand-in reviewer was
   used; the diff was reviewed by reading it.
