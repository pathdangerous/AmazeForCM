# Phase 7.32a: a feed waits for the feeds it depends on

Goal (Bhupen): "I cannot load trades if the security does not exist." A feed can depend on other feeds. It is not loaded until
each feed it depends on has released data for the same business date. It waits, people see why, and it continues on its own
once the dependency is released.

Branch `phase-7.32a` from `main` `a25c82b`. **No model call.** Migration `0049`.

## Tasks

**T1 Dependencies, a person's setting.** Per feed, a versioned, append-only list of the registered feeds it depends on
(`feed_dependencies`). Set in the feed page's Schedule section, beside the SLA panel, by `backend_team`.
`GET /api/amaze/feeds/{id}/load-dependencies` (any backend role) and `POST` (backend team; assumption 19 says why not
`/dependencies`). Typed answers `dependencies_shown`,
`dependencies_saved`; refusals (422) `dependency_cycle` (A on B on A, at any depth), `not_registered`, `self_dependency`.

Migration 0049:
- `feed_dependencies` (id, created_at, feed_id, version, depends_on uuid[], decided_by). Unique (feed_id, version).
  `trg_feed_dependencies_a_guard`: takes the transaction advisory lock `amaze_feed_dependencies` (so two changes that would
  close a cycle between them go one after the other); version = the feed's previous version + 1; no feed twice; not the feed
  itself; each named feed is registered (stage `registered` or `paused`); no cycle through the current versions of every
  feed (a recursive walk). An empty list is a version too (no dependencies).
- `dependency_waits` (id, created_at, feed_id, business_date, waiting_on uuid[], at). `trg_dependency_waits_a_guard`: at most
  one open wait per feed (open: no closure); `waiting_on` names at least one feed and not the feed itself.
- `dependency_wait_closures` (id, created_at, feed_id, wait_id unique, closed_at, reason `dependencies_ready` or
  `business_date_over`, detail). `trg_dependency_wait_closures_a_guard`: the wait is of the same feed.
- All three append-only (UPDATE, DELETE, TRUNCATE refused; a DELETE only while `amaze_delete_feed()` deletes the row's own
  feed: each has a `feed_id`, so `amaze_may_delete()` needs no new branch).
- `amaze_delete_feed()` (as 0048 left it), new version: refuses (`dependent_objects_still_exist`, 2BP01) while another feed's
  current dependency version names the feed; deletes the feed's own three kinds of row.
- Downgrade stops, naming 0049, while any row of the three exists; otherwise it restores 0048's delete function.

Tests: version guard; a cycle of 2 and of 3 refused (step and database); self refused; not registered refused; an edit is
version + 1.

**T2 Waiting, not loading.** Before a fetch-and-load of feed B (the daily job, Load now, the rerun path) code checks each
dependency A: A must have a **released** scheduled load received on B's business date. If any A is not ready, B is neither
fetched nor loaded, a `dependency_waits` row is written and the answer is typed `waiting_on_dependency`, naming the feeds.
Load now says "Waiting for <code> to release data for <date>." No load row is created, so the received-load, abandoned and
running-long rules are untouched.

Tests: A released today, B loads; A held, A not loaded, A released yesterday: B waits, with one wait row; Load now returns
`waiting_on_dependency`; a one-time B with A released loads.

**T3 It continues on its own.** The 7.31 SLA check (every `SLA_TICK_MINUTES`, and "Check SLAs now") also re-tries each open
wait first. Once every A is ready it closes the wait (`dependencies_ready`) and runs B's fetch-and-load as Load now does. It
re-tries only waits that a person or the daily job started. A wait whose business date is over is closed
(`business_date_over`) and not re-tried. While B waits, its late SLA works as today and the breach detail names the feeds
it waits on.

Tests: injected now: a wait, A released, the next check loads B and closes the wait; two checks at once load B once; the late
breach detail names A; a wait from yesterday is closed without loading.

**T4 People see it.** B's feed page shows "Depends on: <codes>" and an open wait ("Waiting for <code> since <time>").
Monitoring gives B an amber reason "Waiting for <code>". A's feed page lists "Feeds that depend on this one".

Tests: vitest for the panel and the wait line; pytest for the monitoring reason.

**Feed delete.** Deleting B removes its dependency rows; deleting A while B's current version names A is refused with the typed
`has_dependents` (409) naming B. Test both.

Out of scope: cross-reference rules (7.32b); an onboarding step for dependencies; dependencies between products.

## Assumptions (none changes scope)

1. **One row per version.** `feed_dependencies` holds the whole list in `depends_on uuid[]` (as a schedule version holds its
   whole setting), not one row per pair. An empty list is how a person removes every dependency.
2. **No foreign key on the named feeds** (`depends_on`, `waiting_on` are arrays). An old version may name a feed deleted since;
   the page shows it as "(deleted feed)". Only the *current* version blocks a delete.
3. **Registered** is stage `registered` or `paused` (a paused feed is still registered; B then waits until it is resumed and
   releases).
4. **Who sets:** `backend_team` only (the prompt). Who reads: any backend role.
5. **Business date.** B's due instant is the one 7.21's matching gives the moment: the slot whose span holds `now` (the same
   tiling `build_deliveries()` uses); with no slot, the latest due instant at or before `now`; with none, `now`. Its date in
   B's schedule time zone is the business date. A one-time B, or a B with no schedule: `now`'s date in the schedule's time
   zone (UTC with none).
6. **"Released on B's business date"**: A has a scheduled load with status `released` whose `received_at`, read in **B's**
   time zone, falls on that date. For a one-time B (or no schedule): A's latest scheduled load is `released`.
7. **The clock.** The check takes `now`: the job's `clock` when one is injected (tests, the demo history), else the server
   time; the SLA check passes its own `now`.
8. **The daily job checks only feeds with a go-live** (a feed without one is fetched and never loaded, so nothing waits).
   A waiting feed is reported as `waiting_on_dependency` in the job's result; its missing-delivery alert still runs.
9. **One open wait per feed** (the database checks it). A second Load now while B already waits writes no second row and
   answers with the open wait. A wait of an earlier business date is closed `business_date_over` before a new one is opened.
   The wait's `waiting_on` is the set found when it was opened; re-tries that still wait write nothing.
10. **Any fetch-and-load that finds the dependencies ready closes the feed's open wait** (`dependencies_ready`, its detail
    says who: "Load now", "daily job" or "SLA check"), in the transaction that checked, before the fetch starts. A fetch that
    then finds the source down is the usual `source_down`: the dependency was no longer what B waited on.
11. **The rerun path checks but writes no wait.** A rerun reruns a held file with a person's reason; the automatic re-try
    runs a fresh fetch-and-load, which is not what the person asked. So the rerun answers `waiting_on_dependency` (no new
    load) and writes no `dependency_waits` row; the person reruns again once A is released. The business date checked is
    that of the held load's delivery (its `received_at`), not today's.
12. **Re-try concurrency.** Each wait is re-tried in its own transaction that locks the feed row first, sees the wait still
    open and writes the closure, then commits and only then runs the fetch-and-load; a second check at once waits on the
    feed row and then finds the wait closed. Lock order: the feed row, then the advisory lock `amaze_feed_dependencies`
    (only when a version is written).
13. **"Check SLAs now"** re-tries waits too (it is the job's own check); `SlaChecked` gains `waits_resumed` and
    `waits_expired`. The job's re-try runs with `SLA_CHECK_ENABLED` only, as the check does (false in the tests' and the e2e
    API).
14. **Late breach words.** A late breach opened while B has an open wait adds "It is waiting for <codes> to release data for
    <date>." to its detail. The breach and its levels are otherwise unchanged.
15. **Monitoring.** An open wait at the row's moment (`as_of`) is amber "Waiting for <codes>" (codes of the wait's
    `waiting_on`). It is read from the wait rows, so a past day shows the waits open at the end of that day.
16. **`has_dependents`** is a named conflict (409) raised by the step before the database is asked, naming the dependents'
    codes; the database refuses too (2BP01), so nothing works around it.
17. **The onboarding's first load** (which calls Load now) reports a wait as its failure text; it does not wait itself.
18. **No change to the e2e stories**: no story sets a dependency. The screens run captures the new (empty) panel.
19. **The path is `/api/amaze/feeds/{id}/load-dependencies`**, not `/dependencies` as the prompt says: phase 7.23 already
    answers `GET /api/amaze/feeds/{id}/dependencies` (what depends on the feed, for the impact; `tests/test_api_impact.py`).
    Renaming that would change an existing API outside this phase; the behaviour asked for is unchanged.

## Files

`migrations/versions/0049_feed_dependencies.py` (new), `core/repositories/tables.py`, `core/repositories/dependencies.py`
(new), `core/domain/dependencies.py` (new), `core/steps/dependencies.py` (new), `core/repositories/errors.py`
(`HasDependents`), `apps/api/transactions.py` (409), `core/steps/sla_check.py`,
`core/steps/monitoring.py`, `core/steps/feed_lifecycle.py`, `core/steps/onboarding.py`, `apps/api/jobs.py`,
`apps/api/main.py`, `apps/api/routers/dependencies.py` (new), `apps/api/routers/amaze.py`, `apps/api/routers/exceptions.py`,
`apps/api/routers/sla.py`, `apps/backend-ui/src/api.ts`, `apps/backend-ui/src/views/DependenciesPanel.tsx` (new),
`apps/backend-ui/src/views/FeedView.tsx`, `apps/backend-ui/src/views/LoadsSection.tsx`,
`apps/backend-ui/src/views/ExceptionsSection.tsx`, tests, `BUILD_PLAN.md`, `CLAUDE.md`, `docs/ui-polish.md`.

## Done when

`pytest -q -n 6`, the backend UI suite, the PoC story (`REQUIRE_FOUR_EYES=true`), the operator story, the demo story and the
screens run (a throwaway `SHOTS_SET`, deleted afterwards) pass; `tests/test_demo_data_scores.py` passes unchanged. One commit.
Do not merge or push. Run `alembic upgrade head` on dev and on Replit (migration 0049).
