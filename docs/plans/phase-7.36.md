# Phase 7.36 — The configured feed as code plus a scheduling file (Azure Data Factory)

Branch `phase-7.36` from `main` `9293ed6`. **No model call. No migration.** Owner ask (Bhupen): the configured feed becomes
code plus a scheduling file that an enterprise scheduler runs, so the platform does not depend on our own scheduler or on the
LLM. The scheduler is Azure Data Factory (as in MacroIQ). Completion of the job triggers a report.

MacroIQ's ADF files were **not attached**: the format below follows Microsoft's documented ADF JSON (pipeline and trigger
definitions as the ADF Studio "JSON view" and the Git integration store them: `{"name": ..., "properties": {...}}`).

## 1. What exists today (read from the code)

- `core/engine/codegen.py` `generate_code()` is pure (no database): it returns `GeneratedCode` (files, statements, always_run,
  sha256). `core/steps/codegen.py` `code_for_feed()` is its one database caller: it reads the configuration and the latest
  profile. Every reader of the code (the Code view preview and diff, the pipeline plan and record, the go-live check and
  `store_code_version()`) goes through `code_for_feed()`.
- `sha256_of(files)` hashes every file; the database recomputes it (0030). The pipeline's `sql_parse` stage reads only
  `*.sql`; `rule_check` only `rules/*.sql`. The local pipeline writer makes parent folders (`ports/pipeline/local.py`).
- The Code view (`apps/backend-ui/src/views/CodeView.tsx`) lists `Object.keys(files).sort()`: any new path is shown.
- Settings read by the job definition, each the version in force: `FeedScheduleRepository.current()` (7.21),
  `DependencyRepository.current()` (7.32a, each feed with its code), `SlaRepository.current()` (7.31/7.31b; receiver and sender
  ladders; recipients are user ids and contact ids), `FilePatternRepository.current()` (7.35).

## 2. Assumptions (none changes the scope)

1. **Where the job is built.** `core/engine/scheduling.py` (pure, no database): `JobSettings` (the input), `job_definition()`
   (the dict) and `adf_export()` (the typed result). `generate_code()` gains `job: JobSettings | None = None` (None = no
   setting, so existing callers and tests are unchanged in behaviour). `code_for_feed()` reads the four settings and passes
   them. No other caller changes.
2. **The code hash now depends on the schedule, the dependencies, the SLA and the file pattern**, not only on the
   configuration. A change to any of them after a passed pipeline run and before go-live means the pipeline must run again
   (`PipelineNotPassed`, 409): code shown = code run. In the onboarding, Schedule & SLA comes before Go-live, where the
   pipeline is run, so the stories are not affected. A change after go-live changes the preview's hash ("differs from latest")
   but never stops a load: `configuration_changed()` compares ids, not the hash (as 7.33a).
3. **The code hash changes for every feed** (new files): a feed with a passed pipeline run must run the pipeline again before
   its next go-live. Existing go-lives still load.
4. **`jobs/<feed_code>.job.json`** (format `amaze.job/1`), keys in a fixed order, `json.dumps(indent=2)` plus a newline:
   `format`, `feed_code`, `feed_name`, `program` (`duckdb`, `spark` paths), `input` (`file_pattern` or null),
   `schedule`, `dependencies` (feed codes, sorted), `sla`, `on_complete` (`{"step": "report"}`).
   - `schedule`: null when no schedule is set; `{"kind": "one_time"}` for a one-time load (no recurrence); recurring:
     `kind`, `frequency`, `weekday` (name, weekly only), `day_of_month` (monthly only: `"1"`..`"28"` or `"last"`),
     `expected_time` (`HH:MM`), `wait_minutes` (the schedule's `grace_minutes`), `timezone` (IANA).
   - `sla`: null when none; else `running_long_minutes` and, per side (`receiver`, `sender`), each event that has levels:
     `[{level, minutes, users: [ids], contacts: [contact ids]}]`. **Never an email**: contacts by id only; the SLA's and the
     schedule's free-text `note` are left out (a note could hold an email).
5. **ADF pipeline** `adf/<feed_code>/pipeline.json`, name `amaze_<feed_code>`, parameters `amazeBaseUrl` (String, default
   `""`: set in ADF) and `feedCode` (String, default the feed code). Activities, each `dependsOn` the one before:
   1. `Check dependencies` — `WebActivity`, `GET {amazeBaseUrl}/api/amaze/scheduler/feeds/{feedCode}/dependencies`.
   2. `Dependencies ready` — `IfCondition` on `@equals(activity('Check dependencies').output.outcome, 'dependencies_ready')`;
      its `ifFalseActivities` is one `Fail` activity whose message is the answer's `message` (7.32a's words: "Waiting for
      <code> to release data for <date>.") and errorCode `waiting_on_dependency`. **Deviation from the brief's three
      activities**: ADF needs an If Condition and a Fail activity to end a run with a clear failure message; the brief's order
      (check, program, report) is kept.
   3. `Run feed program` — `DatabricksSparkPython`, linked service `AmazeDatabricks`, `pythonFile`
      `dbfs:/amaze/pipeline/<feed_code>_spark.py`, parameter the file to load: `output.input_path` of the check.
   4. `Report completion` — `WebActivity`, `POST {amazeBaseUrl}/api/amaze/scheduler/runs`, `dependsOn` `Run feed program`
      with condition `Completed` (it reports success and failure), body: feed code, ADF run id (`pipeline().RunId`), the
      program's `Status` (`@activity('Run feed program').Status`: `Succeeded` or `Failed`).
   Known ADF behaviour, stated in the README: when the program fails and the report succeeds, ADF marks the run succeeded
   (the leaf succeeded); Amaze learns the real outcome from the report.
6. **The two Amaze endpoints the pipeline calls are not built here** (logged as 7.36b, with authentication of ADF to Amaze):
   the read-only readiness check (answer `{outcome: dependencies_ready | waiting_on_dependency, message, input_path}`, from
   7.32a's `waiting()` and 7.35's pattern) and the receiver of "Report completion". The brief puts the receiver out of scope;
   the readiness check is the same kind of new API surface, so building it would widen the scope.
7. **ADF trigger** `adf/<feed_code>/trigger.json`, name `amaze_<feed_code>_schedule`, `ScheduleTrigger`, `interval` 1,
   `startTime` fixed `2026-01-01T00:00:00` (with `Z` for UTC, without for another zone, as ADF requires), `timeZone` the ADF
   name, `schedule` `hours` and `minutes` from the expected time:
   daily `Day`; business days `Week` with `weekDays` Monday..Friday; weekly `Week` with the one weekday; monthly `Month` with
   `monthDays` `[n]`, or `[-1]` for the last day. The trigger passes `feedCode`. Runs at the expected time (not plus the wait
   period). One-time feed or no schedule: **no trigger file**.
8. **Time zones**: an explicit table (IANA name to the Windows name ADF uses), covering UTC and the main market centres. A
   recurring schedule in any other zone is `adf_timezone_unknown`: **no `adf/` file at all** (the job file is still written,
   and the README says why there is no ADF export). Typed results: `adf_exported` (files), `adf_timezone_unknown` (zone,
   message). A one-time feed or no schedule never needs a zone: `adf_exported` with the pipeline only.
9. The README gains, per feed, "## Scheduling (Azure Data Factory)" (generated: what each file does, or why none was
   exported), and the repository README gains "Scheduling (Azure Data Factory)" (what to set in ADF: the Databricks linked
   service and cluster, the program upload to DBFS, `amazeBaseUrl`).
10. Out of scope: deploying to ADF; the two endpoints above (7.36b); other schedulers; our runtime scheduler is unchanged.

## 3. Tasks (test first)

- **T1** `tests/test_scheduling_job.py`: per schedule kind and frequency (one-time has no recurrence; none is null);
  dependencies and both SLA sides present; byte-identical on two runs; no `@` and no note text in the file; `generate_code()`
  emits `jobs/<code>.job.json`.
- **T2** same file: pipeline structure (parameters, activity order and `dependsOn`, Fail message, `Completed` on the report);
  trigger per frequency (Day, business days, Week, Month day and last); zone mapping and `adf_timezone_unknown` (no `adf/`
  file from `generate_code()`); one-time has no trigger; byte-identical twice.
- **T3** `sql_parse` reads only `*.sql` (a test that the new files are not parsed); the full suite, the backend UI suite, the
  operator story; `tests/test_demo_data_scores.py` unchanged.

**Done when:** `pytest -q -n 6`, the backend UI suite and the operator story pass; `tests/test_demo_data_scores.py` passes
unchanged. One commit on `phase-7.36`. Do not merge or push. No migration.
