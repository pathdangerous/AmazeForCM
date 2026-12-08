# Phase 7.39 — Events have SLAs and SLAs have escalation

Branch `phase-7.39` from `origin/main` `b590146`. Owner's request (Bhupen, 8 December): "Events have SLAs and SLAs have
escalation." Configuration is master data, aimed at **teams**, not individuals; each delay level states its real business
impact; the screen is simple and professional. No model call is added. No AI provider or model is added or configured.
Migration `0059`.

Decisions already made by the owner (not asked again): no external research; dropdowns (Mantine `Select` / `MultiSelect`)
are allowed in the SLA table and the dependency picker; "exceptions over tolerance" is its own event; teams replace people
and contacts in ladders; channels are configured and recorded, never sent.

## 1. What was read first

- `CLAUDE.md` in full; `BUILD_PLAN.md` (7.31, 7.31b, 7.32a); `docs/plans/phase-7.31.md`, `phase-7.31b.md` (format).
- 7.31 / 7.31b SLA code: `core/domain/sla.py`, `core/domain/contacts.py`, `core/repositories/sla.py`, `contacts.py`,
  `core/steps/sla.py`, `sla_check.py`, `contacts.py`, `messages.py` (`record_message`: in-app through the contact's user,
  else `external_pending`), `apps/api/routers/sla.py`, `contacts.py`; migrations `0047`, `0053`, `0058` (pattern).
- Other SLA readers: `apps/api/jobs.py` (`SlaCheck`), `core/engine/scheduling.py` (the job definition's `sla` block),
  `core/steps/codegen.py`, `core/steps/deliveries.py` (`record_missing_alerts`: an SLA late event suppresses the daily missing
  alert), `core/steps/monitoring.py` (`severity_of(sla_open=...)`), `core/steps/onboarding.py` (the "Not set yet" list).
- The signals: `core/engine/run.py` (an empty file fails stage `raw` with reason `no_data_rows`; only the message is
  stored, in `loads.failure`), `core/steps/s12_arrival.py` (`breaking_held`, status `held`, no stages),
  `core/steps/s15_certify.py` (held `below_threshold` or `rule_error`; a rule error is a `rule_errors` row),
  `core/repositories/dependencies.py` (`open_wait`).
- UI: `SlaPanel.tsx`, `DependenciesPanel.tsx`, `steps/SchedulePanel.tsx`, `ContactsView.tsx`, `navigation.ts`, `api.ts`;
  e2e `tests/demo_story.spec.ts` (the Schedule & SLA hook), `operator_flow.ts`.
- Tests: `test_sla.py`, `test_sla_check.py`, `test_sla_sides.py`, `test_db_sla.py`, `test_sla_job.py`,
  `test_api_sla_check.py`, `test_demo_sla.py`, `test_monitoring_sla.py`, `test_scheduling_job.py`, `test_feed_delete.py`,
  `test_rule_errors.py`, `test_dependency_retry.py`, `test_commit_visibility.py`, `test_migrations.py`, `test_demo_seed.py`.

## 2. Assumptions the prompt leaves open

| # | Assumption |
|---|---|
| A1 | **One event per signal, most specific first.** A missing delivery (no load by due + the schedule's wait period, no drop-folder file waiting): `upstream_delayed` if a 7.32a dependency wait of the feed is open, else `waiting_for_file`. A finished scheduled load: `wrong_format` (held by step 12 as `breaking_held`), then `empty_file` (failed at stage `raw` with the no-data-rows message), then `exceptions_over_tolerance` (held by certification, `held_consumers_warned`, and no `rule_errors` row for the load), then `load_failed` (failed and rolled back for any other reason, or held for any other reason, a rule error included), then `success` (released). `running_long` is judged on its own while a load is still `received` and closes when it finishes. |
| A2 | **A breach opens only for the most specific event, and only if the feed's SLA configures it.** A feed that configures `waiting_for_file` but not `upstream_delayed` is not paged while a dependency wait is open (the dependency is the cause; 7.32a's own wait line still shows on Monitoring). |
| A3 | `success` is **logged only**: the released load and its certification are the log. It is never a breach and never sends; it is not offered in "Add event" and the database refuses it in a configuration. |
| A4 | **SLA minutes.** Only `running_long` has minutes of its own (1 to 1440, required). `waiting_for_file` and `upstream_delayed` use the schedule's wait period (shown read-only in the SLA column); the four outcome events fire at the outcome ("At the outcome"). The catalogue says which with a column `sla_kind` (`minutes`, `wait_period`, `at_outcome`, `none`), beside the five the prompt names. |
| A5 | **A level is one or more rows.** Each row names one team; rows of the same event, side and level share one "After" (minutes after the breach). Level 1 is at 0; each later level has more minutes; at most 4 levels per event and side; levels are numbered per event and side, as 7.31b numbered them. Impact is required on every row from level 2 (at most 500 characters), optional on level 1. |
| A6 | **Channels per row**, one or more of `in_app`, `email`, `sms` (a MultiSelect). `in_app`: each user member is told in-app and each contact member gets 7.31b's `message_sends` row (in-app through its user, else `external_pending`). `email`: recorded `not_sent` naming the team's group email. `sms`: recorded `not_sent` naming the team's on-call number. Saving a row with `email` on a team without a group email, or `sms` on a team without an on-call number, is refused (422); a team edited later to lose it is recorded `not_sent` with no address, and the notice says so. |
| A7 | **A team** has: name (1 to 200 characters, unique among current teams, case-insensitive, checked by the step), side (`receiver` "Our side" or `sender` "Provider side"), group email (optional; the contacts' email shape), on-call number (optional free text, at most 50 characters), members (at least one; users from the Identity port and/or current 7.31b contacts). A team version is never changed; an edit is version + 1. Only `backend_team` may add or edit; every signed-in backend user may read. |
| A8 | **A row's Side and its team's side may differ** (the database does not check it): the conversion makes a backend user who sat on a provider-side ladder into a receiver-side team. The Team dropdown groups teams by side, the row's side first. |
| A9 | **Conversion** (migration 0059, and the same SQL function for a 7.31-shaped body that the API still accepts): every version of every feed's SLA. `late` -> `waiting_for_file` **and** `upstream_delayed` (7.31's late fired whether or not a dependency wait was open); `failed` -> `load_failed`, `wrong_format`, `empty_file` **and** `exceptions_over_tolerance` (7.31's failed fired for every failed or held load); `running_long` stays, its minutes from `running_long_minutes`. Each user or contact becomes a one-member team (reused when a team whose current version has exactly that one member exists): a user's team is named by the display name the caller passes (the migration has no Identity port, so it uses the user id) and is receiver side; a contact's team takes the contact's name, side and email (as group email). Every converted row has channel `in_app`; levels 2 to 4 get the impact "Converted from the 7.31 ladder: impact not stated yet." |
| A10 | **Old breaches stay readable and keep escalating**: a breach with the old code `late` escalates on its config's `waiting_for_file` ladder, `failed` on `load_failed`. Its sends before 0059 keep their users and contacts and show no team. A new breach for the same due (any of `late`, `waiting_for_file`, `upstream_delayed`) or the same load outcome (any of `failed` and the four outcome events) is refused by a unique index, so an old open breach is never doubled. |
| A11 | **The 7.31 shape stays accepted** by `POST /feeds/{id}/sla` (a body without `events`): the step writes the 7.31 rows (`sla_levels`, unchanged guard), then converts them on the same version with the SQL function, passing the users' display names. The UI posts the new shape only. |
| A12 | **One notice per person per send.** A user in two teams of the same level is told once (the first team by name); a contact is recorded once per send (`uq_message_sends_escalation_contact` stays). |
| A13 | **The notice line** (T6) is `"<Event name>, level <n>[ (provider side)]. Impact: <impact or "not stated">. Team: <team>, on call: <number or "not set">."`; several teams of one level are joined `"; "` after "Team:". The subject keeps 7.31's form `SLA <event words> level <n>[ (provider side)]: <feed code>` with the new event words. The body is the breach detail, then the line, then "<minutes> minutes after the breach (<time>)". |
| A14 | **Monitoring** shows, per open breach, `"SLA " + the line` of the highest receiver-side level sent (else the highest sender-side level); a breach with no team send yet (opened before 0059, or level 1 not sent) keeps 7.31's `"SLA <event words> open at level <n>"`. It still colours nothing; `running_long` stays amber. |
| A15 | **Missing alert.** `record_missing_alerts` stays quiet when the SLA in force configures `waiting_for_file` or `upstream_delayed` (7.31's "late"). |
| A16 | **The job definition's `sla` block** (7.36) becomes the new shape: `{"events": [{"event", "sla_minutes", "ladder": [{"level", "after", "side", "team_id", "channels", "impact"}]}]}`, ids only. A feed with no SLA still writes `null`, so the code SHA of every feed without an SLA is unchanged; a feed with one gets a new code version at its next code run. |
| A17 | **Demo teams** are seeded by `python -m core.seed --demo` (a second line, "demo teams: 5 inserted, 0 already present"), not by `seed_demo()`, whose return value tests pin. The two provider teams are built on two seeded synthetic contacts in the existing demo contact pattern (organisation "Synthetic Vendor", `@vendor.example`, sender side, no app user): "Sam Support" (support@vendor.example) and "Morgan Manager" (management@vendor.example); group emails `support@vendor.example`, `management@vendor.example`. Receiver teams: "IT Operations L1" (Eden, `dev-exceptions`; group email `it-ops-l1@amaze.example`, on call "+44 7700 900101"), "Operations Head" (Olive, `dev-operator`; `ops-head@amaze.example`, "+44 7700 900102"), "Equities Business" (Riley, `dev-requester`; `equities@amaze.example`). Matched by name, inserted once. `e2e/prepare.py` seeds them too, so the stories can pick them. |
| A18 | **Teams page**: Govern -> Teams (`#/teams`), for the `backend_team` role, beside Contacts: a table (name, side, group email, on call, members, version), Add team, Edit (a new version). Members is a MultiSelect of users and contacts. |
| A19 | **Where the SLA table shows**: the same `SlaPanel` on the Schedule & SLA step and the feed page's Schedule section (one component, as 7.31b). Read view: the table; "Change SLA" turns it into the editable table. The breaches list below stays and gains the line. |
| A20 | **Selectors in the Playwright stories** change in the two places named (the SLA table and the dependency picker) and nowhere else: the demo story's Schedule & SLA hook. The operator story does not touch either place. |
| A21 | The per-feed version guard on `sla_configs` and the old `sla_levels` guard are unchanged. |

## 3. The event catalogue (T2)

`sla_event_types`, seeded by migration 0059, append-only, in this order (`position`):

| code | name | fires when | SLA | notifies |
|---|---|---|---|---|
| `waiting_for_file` | Waiting for file | no file by the expected time + the wait period (7.31's late), no dependency wait open | wait period | yes |
| `upstream_delayed` | Upstream delayed | as above, while a 7.32a dependency wait is open | wait period | yes |
| `running_long` | Running long | a load still received N minutes after it was received | minutes | yes |
| `wrong_format` | Wrong format | the arrival was held as `breaking_held` | at outcome | yes |
| `empty_file` | Empty file | the file has a header and no data rows | at outcome | yes |
| `exceptions_over_tolerance` | Exceptions over tolerance | held by certification below the trust threshold | at outcome | yes |
| `load_failed` | Load failed | failed and rolled back, or held for a reason not listed above | at outcome | yes |
| `success` | Success | released | none | no (logged only) |

Closing (as 7.31): a due event closes when the delivery has a load; `running_long` when the load is no longer received; an
outcome event when a later scheduled load of the feed is released.

## 4. Migration 0059

New tables (each append-only: UPDATE, DELETE, TRUNCATE refused; a DELETE only while `amaze_delete_feed()` deletes the row's
own feed, for the tables with a `feed_id`):

1. `teams` (team_id, version, name, side, group_email, on_call, users text[], contacts uuid[], decided_by). Checks: version
   >= 1, name 1-200, side, group email shape, on call 1-50 when given, at least one member. `trg_teams_a_guard`: version =
   the team's previous + 1; no blank user; every contact exists.
2. `sla_event_types` (code, position, name, description, fires_when, sla_kind, notifies). Eight seeded rows; no feed.
3. `sla_config_events` (feed_id, sla_config_id, event -> sla_event_types, sla_minutes). Unique (config, event). Checks:
   not `success`; `sla_minutes` set exactly for `running_long`, 1-1440. `trg_sla_config_events_a_guard`: the config is the
   feed's latest and of the same feed; `waiting_for_file` and `upstream_delayed` refused while the feed's current schedule is
   one-time (7.31's late rule).
4. `sla_ladder_steps` (feed_id, sla_config_id, event, side, level, after_minutes, team_id, channels text[], impact). Unique
   (config, event, side, level, team). Checks: side; level 1-4; after 0-10080; channels non-empty and within
   `in_app`/`email`/`sms`; impact required from level 2 (1-500 characters). `trg_sla_ladder_steps_a_guard`: the config is the
   feed's latest and of the same feed; the event is configured on it; the team exists; no channel twice; level 1 at 0
   minutes; level n needs level n - 1 of the same event and side, with fewer minutes; rows of one level share one "after";
   no row is added below a later level.
5. `escalation_team_sends` (feed_id, escalation_send_id, team_id, team_version, channel, impact, status, address,
   users text[], subject, body). Unique (send, team, channel). Checks: `in_app` is `sent` with no address; `email` and `sms`
   are `not_sent`. `trg_escalation_team_sends_a_guard`: the send is of the same feed; the team version exists.

Changed, each the least change (old rows stay valid):

1. `sla_breaches.ck_sla_breaches_event`: the three 7.31 codes plus the seven new ones (not `success`).
2. `sla_breaches.ck_sla_breaches_due_or_load`: the due events are `late`, `waiting_for_file`, `upstream_delayed`.
3. New partial unique indexes on `sla_breaches`: one breach per (feed, due) among the due events; one per (feed, load)
   among `failed` and the four outcome events. The 0047 indexes stay.
4. `escalation_sends`: new column `teams uuid[]` (default `{}`); `ck_escalation_sends_recipients` counts users, contacts and
   teams (a level sent only by email or sms tells no user). This is the only loosened check, and T3 names it ("sends record
   team").
5. `amaze_delete_feed()` (as 0058 left it), new version: also deletes `escalation_team_sends` (before `escalation_sends`),
   `sla_ladder_steps` and `sla_config_events` (before `sla_configs`).
6. New function `amaze_sla_convert_0059(config, names jsonb, by text)`: the conversion of A9 on one config.

The upgrade converts every existing configuration (A9) before the new guards' triggers are created (older versions are
converted too, so an old breach keeps its ladder). Downgrade stops, naming 0059, while any team, configured event, ladder
row, team send, send with teams or breach with a new code exists. PostgreSQL 14 features only.

## 5. Tasks

- **T1 Teams.** Domain `core/domain/teams.py`, `core/repositories/teams.py`, `core/steps/teams.py`, router
  `apps/api/routers/teams.py`; `TeamsView.tsx` and the Govern menu entry; `seed_demo_teams()`. Tests
  `tests/test_teams.py` (version guard, email shape, a member must exist, an edit is version + 1, the seed) and
  `TeamsView.test.tsx`.
- **T2 Catalogue and events.** `sla_event_types`; the classification of A1 in `core/steps/sla_check.py`. Tests
  `tests/test_sla_events.py` (each event from its signal and no other, success never sends, the most specific rule).
- **T3 The configuration on teams.** `core/domain/sla.py` (new `SlaTableInput`, `SlaConfig` on events), repository, step,
  the check's sends, the router (both bodies), job definition, Monitoring input, missing alert. Tests
  `tests/test_sla_teams.py` (conversion keeps behaviour, refusals, sends record team/channel/impact, old breaches),
  `test_migrations.py` (0059 up/down/up and the downgrade refusal). The 7.31 suites adapted (section 6).
- **T4 The screen.** `SlaPanel.tsx` rewritten as the SLA table; `SlaPanel.test.tsx`; CLAUDE.md's exception; the demo
  story's Schedule & SLA hook.
- **T5 The dependency picker.** `DependenciesPanel.tsx` as a searchable MultiSelect; `DependenciesPanel.test.tsx`.
- **T6 Impact where people see it.** The notice line in the check's notices and Monitoring's reason. Tests in
  `tests/test_sla_teams.py` and `tests/test_monitoring_sla.py`.

## 6. Results and deviations

### Delivery and deviations

- Replit: Python 3.14 through the standalone runtime with the workspace and baseline packages on `PYTHONPATH`.
  Development was at 0058. Applied 0059, then `core.seed --demo`: 3 existing products, 5 new teams. Checked the Teams
  page in the preview. No demo reset, external delivery, provider change or new model call.
- T1: the Teams page uses native membership checkboxes rather than A18's MultiSelect. The owner's exception covers only
  the SLA table and dependency picker. `apps/api/main.py` and `transactions.py` integrate the routes; `App.tsx`,
  `navigation.ts`, `App.persona.test.tsx` and the `phase711.shell.test.tsx` menu snapshots include Govern -> Teams.
  `test_demo_seed.py` expects the additional CLI line. `e2e/prepare.py` seeds the demo teams.
- T2: `core/engine/run.py` exposes the existing no-data-rows text as a constant shared with the classifier. The
  catalogue and new row models were introduced alongside 0059, ahead of the individual event and configuration tests.
- T3: see section 4 for every guard change. Typed the seed columns for Alembic offline replay and explicitly required
  non-null minutes for `running_long` (SQL CHECK accepts unknown). `test_migrations.py` advances HEAD and tests the
  conversion and downgrade; these extra checks were written after the migration, not RED first.
- Legacy assertions: `test_sla.py` reads running minutes and teams from events; `test_sla_check.py` checks the new
  waiting-for-file event and subjects; `test_sla_sides.py` checks both sides through teams and runs the conversion on
  its raw 0047 fixture inserted after migration. `test_api_sla.py` counts configurable events. `test_demo_sla.py`
  checks the held load's exceptions-over-tolerance subject and count. `test_rule_errors.py` expects `load_failed`.
  `test_commit_visibility.py` checks the held event, subject and team send. `test_monitoring_sla.py` expects A14.
  `test_scheduling_job.py` checks the id-only job shape. `test_feed_delete.py` includes the three new feed tables.
  `core/steps/deliveries.py` uses the two new due events. No change to the 7.31 config version or legacy ladder guards.
- T4/T5: `api.ts` models the response and table body. Both views reuse `SlaPanel`; `src/test/fixtures.ts` opts the
  two panel tests into Mantine test mode because jsdom leaves transitioned options hidden. Replaced the old checkbox
  interaction in `DependenciesPanel.test.tsx` with search and selection; 7.32a backend tests and rules are unchanged.
  Only the demo Schedule & SLA hook used the replaced selectors. Neither story selected dependencies.
- T6: implemented before the panels. The notice formatter lives in the SLA domain, shared by the check and the read
  model. Each breach exposes its line to the panel. Monitoring appends it without changing severity.

### Checks

| Task | RED | GREEN |
|---|---|---|
| T1 | Backend and UI failures recorded in the first session; exact lines unavailable after the temporary directory was cleared | 128 passed in the backend regression run; five Teams view tests passed in the UI suite |
| T2 | 1 collection error (missing `EMPTY_FILE_MESSAGE`) | 16 passed |
| T3 | 10 failed, 8 passed | 34 passed with T2; 226 passed in the broader regression run; 4 migration checks passed |
| T4 | 4 failed in the combined panel run | 5 passed including an additional edit check |
| T5 | 1 failed, 2 passed | 4 passed including a second selection |
| T6 | 5 failed, 17 passed | 38 passed with T2 and T3 |

- `pytest -q -n 6`: `2 failed, 5625 passed, 1 skipped in 941.49s (0:15:41)`. Both failures were in unchanged
  `test_azure_strict_schemas.py` error redaction assertions. The process environment overrides the test fixture's
  synthetic settings. With the four workspace Azure variables excluded for the test process only, that file had
  `19 passed in 1.72s`. No application, provider, workspace setting or test changed for this.
- Full `pytest -q -n 6` with the same process-only isolation: `5627 passed, 1 skipped in 974.84s (0:16:14)`.
  `tests/test_feed_program.py:340` skipped because PySpark is not installed.
- `pytest -q -m serial`: `5 passed, 5639 deselected in 18.56s`.
- `npm --prefix apps/backend-ui test`: `Test Files  77 passed (77)`, `Tests  611 passed (611)`. TypeScript: no diagnostics.
- Playwright, one run of each story config on the isolated test schema: operator `2 passed (57.5s)`; demo
  `1 passed (1.5m)`. Used the existing browser and libraries.
