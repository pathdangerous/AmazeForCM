# Phase 7.31: SLAs by event, with escalation level by level

Owner ask (Bhupen): SLAs by event with escalation, because nobody watches Monitoring at night. A breach is recorded within
minutes, not at the next 06:00 UTC daily run, and people are told level by level. Branch `phase-7.31` from `main` (c33ee35).
Migration `0047`. **No model call anywhere in this phase**: an SLA is a person's setting, like a schedule (7.21), and the check
is code. Out of scope: external or provider contacts, email or Teams, an onboarding step, fetching on the check, per-feed fetch
times, drift as an event.

## 1. What exists (read before designing)

1. `core/steps/deliveries.py` (7.21) is the one place that matches loads to expected deliveries: the schedule version in force at
   the due instant, `received_at`, the wait period (`grace_minutes`). `record_missing_alerts()` tells the owner once per missing
   delivery (`delivery_alerts`), called by the daily job only.
2. The Scheduler port has `schedule_daily` and `run_soon`; nothing runs every few minutes.
3. `stored_file_check()` / `stored_file_waiting()` (7.28b, `core/steps/feed_page.py`) say whether the drop folder holds a file newer
   than the feed's last fetch, with no connection held while the folder is listed.
4. `amaze_delete_feed()` was last given a new version by 0039; every new per-feed table must be added to it
   (`tests/test_feed_delete.py` checks every table with a `feed_id`).
5. `severity_of()` (7.24) is the one function that colours a Monitoring row.

## 2. Assumptions (numbered; none changes scope)

1. **No model call, no proposal, no `proposal_log` row.** An SLA is a person's setting (rule 1 is about agents); the person and
   the moment are recorded. A test asserts `proposal_log` is untouched by setting, checking and showing.
2. **Storage.** `sla_configs` (feed_id, version, decided_by, note, `running_long_minutes`) and `sla_levels` (sla_config_id, event,
   level, minutes, recipients `text[]`). Both append-only (UPDATE, DELETE, TRUNCATE refused; DELETE only inside
   `amaze_delete_feed()`). A change is a new config version with all its levels (rule 7).
3. **The database guards** (`trg_sla_configs_a_guard`, `trg_sla_levels_a_guard`): the config version is the previous plus 1; a level
   is 1 to 4 and the previous level of that config and event plus 1 (so a gap is refused); level 1 has 0 minutes and each later
   level more minutes than the one before; at least one recipient, none blank; levels go only on the feed's latest config;
   `running_long` levels need `running_long_minutes >= 1` on the config; `late` levels are refused while the feed's current
   schedule is one-time. The step says the same first (`InvalidSla`, 422) so a refusal is named before anything is written.
4. **Unknown user** is checked by the step against the Identity port (a backend user: any role except `requester`), not by the
   database, which does not know the users (as 7.21 checks the time zone name in the step). 422.
5. **Who may set it:** `backend_team` or `exception_manager` (403 otherwise); every backend role reads.
6. **Typed outcomes:** `GET .../sla` gives `sla_shown` (the version in force, every version, the breaches of the last 30 days,
   counts per event, and `arrived_not_loaded`) or `sla_not_set`; `POST .../sla` gives `sla_saved` (every save is a new version,
   also one that repeats the last; there is no `sla_unchanged` in the brief). An event with no levels is off; a version with no
   levels at all switches every event off and is still `sla_shown`.
7. **The breach moment** (from which a level's minutes count): `late` = due + wait period; `failed` = the load's `finished_at`
   (its `received_at` if none); `running_long` = `received_at + running_long_minutes`. Level *n* is due at the moment + its
   minutes. The ladder is the config version in force when the breach opened (kept on the breach), so a later edit does not
   rewrite a breach that is under way.
8. **Lookback.** A breach whose moment is more than 24 hours before `now` is not opened, so switching an SLA on does not page
   anyone about last week. A moment after `now` is not a breach yet.
9. **Feeds checked:** registered feeds whose SLA in force has at least one level. A paused feed is not fetched and is not checked.
10. **Late** is judged by `deliveries_for_feed()` with the injected `now`: a delivery row with no load whose due + wait period is
    at or before `now`. (At exactly due + wait the 7.21 row says `awaited`; the SLA counts that instant as breached, as the brief
    asks: "at due + wait gives level 1".) A one-time schedule or no schedule has no late breach.
11. **Arrived, not loaded.** A drop-folder file newer than the feed's last fetch counts as arrived: no late breach opens for that
    feed in that check. The folder is listed with no connection held. An already open late breach is not closed by it (only a
    received load closes one). The check result counts these feeds (`arrived_not_loaded`), and the SLA panel says
    "A file has arrived and is not loaded yet".
12. **Failed:** a scheduled load that is `failed_rolled_back` or `held` (a rerun is a scheduled load too). **Running long:** a
    scheduled load still `received`.
13. **Closures** (`breach_closures`, one per breach): late closes when the delivery of that due instant has a load (that load);
    running_long when the load is no longer `received`; failed when a later scheduled load of the feed (later `received_at`) is
    `released`. `closed_at` is the check's `now`. A closed breach sends no further level (the database refuses it too).
14. **Sends** (`escalation_sends`, unique per breach and level; the guard needs level *n*-1 sent first and refuses a send on a
    closed breach). The row is written first, then each recipient is told in-app in the same transaction:
    subject `SLA <event> level <n>: <feed code>` (`running long` in words), body the detail, link `#/feed/<id>/schedule`.
15. **Two checks at once.** Each feed is checked in its own transaction that locks the feed row first (the usual lock order); the
    second check waits and then sees the first one's rows, and the unique keys stop a duplicate even so. Each feed's order:
    close, open, send.
16. **The breach row:** `sla_breaches` (feed_id, event, `due_at` for late, `load_id` for the others, `sla_config_id`,
    `breached_at` (the moment), `opened_at` (the check's `now`), detail). Unique per (feed, event, due_at) for late and per
    (feed, event, load_id) for the others (partial unique indexes). Append-only.
17. **No double alert.** `record_missing_alerts()` skips a feed whose SLA in force has a `late` level; other feeds keep today's
    behaviour.
18. **The job.** `Scheduler.schedule_every(job_id, func, minutes)` (local: an APScheduler interval trigger; Azure stub:
    `NotImplementedError`). Job `sla_check` every `SLA_TICK_MINUTES` (default 5) when `SLA_CHECK_ENABLED` (default true;
    `false` in `e2e/serve_api.py` and set to `false` by `tests/conftest.py`, so no test's API runs it on the dev database).
    `list_jobs()` stays the daily jobs only.
19. **Check SLAs now:** `POST /api/amaze/sla/check`, exception_manager only, `now` = the server time, typed `sla_checked` with
    `opened`, `sent`, `closed`, `arrived_not_loaded`. Like Load now, it stands in for the scheduled job.
20. **Monitoring:** a breach is open as of `as_of` when opened by then and not closed by then. An open `running_long` breach makes
    the row amber with the reason "Running long". Each open breach adds the reason line "SLA <event> open at level <n>" (the
    highest level sent); that line does not colour a row (no other colour rule changes).
21. **The panel** (feed page, Schedule section, "SLA and escalation"): per event up to 4 levels, minutes as a number input,
    recipients as native checkboxes of the backend users, running long's "after N minutes" input; native selects/inputs only.
    Below it the breaches of the last 30 days per event: opened, closed or open, each level sent (to whom, when), a count per
    event. Read by every backend role; the form only for backend_team and exception_manager.
22. **Delete:** `amaze_delete_feed()` gets a new version (from 0039's text) that deletes escalation_sends, breach_closures,
    sla_breaches, sla_levels and sla_configs of the feed.
23. **Demo (T5).** The bond feed is created in Part 7, so the SLA step goes inside Part 7, after its go-live and before v2 is
    stored (the brief's "before Part 7" cannot be done as worded). Eden presses **Check SLAs now** to stand in for the 5-minute
    job. The header and Part 0 name the phase-7.31 commit and 0047, to be updated again to the merge commit after the merge.

## 3. Migration 0047

- Tables `sla_configs`, `sla_levels`, `sla_breaches`, `escalation_sends`, `breach_closures` with their checks and keys.
- Functions and triggers: `amaze_guard_sla_config()` / `trg_sla_configs_a_guard`, `amaze_guard_sla_level()` /
  `trg_sla_levels_a_guard`, `amaze_guard_escalation_send()` / `trg_escalation_sends_a_guard`; the existing
  `amaze_refuse_update_delete()` and `amaze_refuse_truncate()` on all five tables; `amaze_delete_feed()` in a new version.
- No existing guard is loosened. Downgrade stops, naming 0047, while any SLA row exists.

## 4. Tasks (test first; RED then GREEN pasted)

- **T1** migration 0047, rows, repository, `core/steps/sla.py` (set and show, typed), `GET/POST /api/amaze/feeds/{id}/sla`.
- **T2** `schedule_every` on the port, `core/steps/sla_check.py` (no clock, no fetch, no load), the `sla_check` job, the skip in
  `record_missing_alerts()`.
- **T3** `POST /api/amaze/sla/check` and the Monitoring button.
- **T4** the SLA panel on the feed page; Monitoring's running long and open-breach reasons.
- **T5** the demo path as a pytest, the demo script, `tests/test_demo_data_scores.py` rerun unchanged.

## 5. Done when

`pytest -q -n 6`, the backend UI suite, the PoC story (`REQUIRE_FOUR_EYES=true`), the operator story, the demo story and the
screens run pass. CLAUDE.md has a 7.31 entry; `docs/ui-polish.md` has this phase's items. One commit on `phase-7.31`; not
merged, not pushed. Run `alembic upgrade head` on dev and on Replit (migration 0047) after the merge.
