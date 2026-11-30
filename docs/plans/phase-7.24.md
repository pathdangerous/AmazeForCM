# Phase 7.24: Monitoring and the Exception manager (schedule, monitoring and exceptions in one place, across all feeds)

Owner ask: "schedule, monitoring, exception manager" in one place, across all feeds. Branch `phase-7.24` from `main` (666039a).
**No migration** (the next would be 0042): both pages read tables that exist, and the actions call endpoints that exist.
If a migration or any guard change turns out to be needed, STOP and ask.

Rules unchanged: rule 1 (a person decides every proposal; the page's buttons are the existing decisions), rule 2 (no model call
in the run engine or entitlement), rule 3 (typed outcomes), rule 4 (a model call is logged: **this phase adds no model call
path**; "Propose fixes" runs the existing `ExceptionFixAgent` through the existing endpoint, which logs it as on the feed page),
rule 7 (nothing is edited in place). **No guard is loosened or worked around.**

## 1. Assumptions (numbered; none changes scope; three are decisions for the owner, marked **Ask**)

1. **One group, one row.** A row of the Exception manager is one exception group of one load: a rule key and a value pattern
   within a load (phase 7.14). "Rows flagged" is that group's count. The same rule and pattern in two loads is two rows.
2. **Scope = every held scheduled load that has flagged rows, of a registered or paused feed, whatever its age** (a held
   delivery nobody fixed is still an outstanding exception; the age filter is what finds the old ones). A released load's
   flagged rows are not listed: only a held load takes fixes (7.14, assumption 6).
3. **Status of a group** (one function, `group_status()`, a test for each value):
   - first, by the load's reruns (loads with `rerun_of_load_id` = this load): a rerun that was **released** makes every group of
     the load `rerun_released` (closed);
   - else a group whose fix is approved as a waiver or a transformation (`resolved`) while a rerun of its load is **still
     held** is `rerun_held`;
   - else by the group's own state (7.14): `open` stays `open`; `fix_pending` is `fix_proposed`; `waiting_for_owner` is
     `waiting_owner`; `referred` is `referred_to_provider`; `waived` and `transformation_approved` are `resolved`.
4. **The default list hides the closed statuses `resolved` and `rerun_released`** (the owner said resolved groups only when
   `status=resolved` is asked; a group whose load was released by a rerun is closed the same way, so it is shown only for
   `status=rerun_released`). The counts by status always show all seven, so a chip can be clicked to see the closed ones.
   *Ask: Q1* (hiding `rerun_released` by default is my reading, not the owner's words).
5. **Open** means `open`, `fix_proposed`, `waiting_owner` or `referred_to_provider` (`OPEN_STATUSES`). `rerun_held` is listed by
   default but is not "open" (the fix is done; the data is still held). Monitoring counts "open exception groups" with
   `OPEN_STATUSES`.
6. **Who decides next** (`next_role`, `next_person`): `open` data_steward (proposes or adds a fix); `fix_proposed` the role of
   the fix's next approval step; `waiting_owner` data_owner, and `next_person` the feed's registered owner; `referred_to_provider`
   data_steward (reruns once the provider has corrected the file); `resolved` and `rerun_held` data_steward (reruns); `rerun_released`
   none. A read of existing facts; no new rule.
7. **First seen and age.** First seen is the `received_at` of the **first load of the rerun chain** (walk `rerun_of_load_id`
   to its root), so a group of a rerun is not "new". Age is whole days from first seen to now. "Age > N" means `age_days > N`.
8. **Consumers affected** are the 7.23 consumers of the feed (`consumers_of_feed()`): requesters of requirements selecting the
   feed and users with a current grant. One count per row; it does not change with the group.
9. **Counts.** `by_status` counts every status for the groups that match the feed, rule and age filters (never the status
   filter), so the chips stay whole. `by_feed` and `by_rule` count the groups **in the list** (all filters, including the
   default hiding of the closed statuses).
10. **Paging.** `page` is 1-based, 25 groups a page, oldest first (then rows flagged, feed code, rule key, pattern). `feed`
    is a feed id or a feed code; `rule` is a rule key; `status` one of the seven; `age` a whole number of days.
11. **Typed outcomes of the list**: `exceptions_found`; `no_exceptions` (reason `no_held_load_has_exceptions` or
    `nothing_matches_the_filters`, with the counts); `feed_not_found` (a `feed` that is no feed). An invalid status or page is a 422.
12. **Bulk actions are the feed page's own endpoints, called once per load** (per feed, behind the scenes, by the page):
    Propose fixes `POST /loads/{id}/exceptions/propose`, Approve selected fixes `POST /loads/{id}/exceptions/decision`,
    Rerun held load `POST /loads/{id}/rerun`. **No new server endpoint, no new write.** Because the existing propose endpoint
    asks the agent about *every open group of a load* (as on the feed page), **Propose fixes covers each selected group's
    whole load**; the page says so before it runs ("2 loads: BEST_SEC (4 open groups), ...") and the result names how many groups
    each load got. Approve sends only the selected groups that have a pending fix (the others are counted as skipped, in words).
    Rerun needs a reason, sent to each load. Each call is its own transaction; one load failing does not stop the others, and the
    page shows each load's typed outcome or its refusal. *Ask: Q2* (a per-group Propose fixes needs an optional `group_keys` on the
    existing endpoint; not done here).
13. **Approver rules are the server's.** The page enables a button for a backend role, never for the requester; a click the person
    may not make (a steward at an owner step) is refused by the endpoint and shown as the refusal. The buttons are never the check.
14. **Monitoring: one row per registered feed** (`stage = registered`); a paused feed is not fetched and is not listed.
15. **The day is a UTC day.** `date` defaults to today (UTC); `as_of` is the end of that day, or now if the day is today. A date
    after today is `date_in_future`; no registered feed is `no_registered_feeds`.
16. **Today's delivery status** comes from `deliveries_for_feed()` (7.21), the one place that matches loads to expected
    deliveries: the delivery due on that day gives `on_time`, `late` (with the minutes past the grace), `missing` or `awaited`;
    no recurring delivery due that day and a load received gives `unexpected`; no delivery due and no load gives **`not_due`**
    (not in the owner's list; a business-days feed on a Sunday needs an answer that is not an alarm); `schedule_not_set` gives
    `not_scheduled`; a one-time feed gives `one_time`. A second delivery for one due is counted as `unexpected_loads` on the row.
17. **Past days.** What happened *that day* is exact from append-only rows (deliveries, the loads received up to the end of the day,
    the pipeline runs up to the end of the day). **Exception groups and drift findings are shown as they stand now** for those
    loads (a fix decided later cannot be un-decided from the tables); the response says so (`history_note`) and the page prints it
    whenever the date is not today.
18. **Held.** A feed's `held_loads` is the number of its held scheduled loads (up to `as_of`) whose groups are not all closed
    (so a held load rerun and released is not counted). **Red for "held" means the feed's latest scheduled load is held**: its
    current data is not what the schedule promised. Older unresolved held loads are amber through their open exception groups.
    (Otherwise one held Monday three weeks ago would make a feed red for ever.) *Ask: Q3.*
19. **Open drift findings** are the pending drift actions (`profile_action` proposals) of the feed's latest drifted delivery
    (`drift_of_feed()`). **Breaking drift** is a latest scheduled load whose `arrival_outcome` is `breaking_held`.
20. **Severity** (code, `severity_of()`, a test per rule): **red** = delivery `missing`, or the latest scheduled load held, or
    breaking drift; **amber** (when not red) = delivery `late`, or open exception groups, or the last pipeline run not `passed`;
    **green** otherwise. Open drift findings are shown but do not colour a row (the owner listed only breaking drift). The row
    carries its reasons in words.
21. **Last pipeline run** is the newest `pipeline_runs` row of the feed up to `as_of`; none is "no run yet" and is not a failure.
22. **Recent alerts** (last 20 up to `as_of`, newest first) read three tables, each once: `delivery_alerts` (a missing delivery
    told), held scheduled loads (the load's `received_at`), and `impact_records` of every kind except `load_held` and
    `delivery_missing` (those two are the same event as the first two). Each has its time, feed and a sentence.
23. **Deep links.** `#/feed/<id>/<section>` (section: `deliveries`, `loads`, `exceptions`, `drift`, `code`, `impact`) opens the feed
    page at that section: the page selects the tab (`deliveries`, `impact`) or scrolls to `section-<name>`. `#/feed/<id>` is unchanged.
24. **Colours.** Severity badges are fills with their word and a mark (never colour alone). Six new colours in `theme.ts`
    (`sevRed`/`sevRedText`, `sevAmber`/`sevAmberText`, `sevGreen`/`sevGreenText`), each pair in `CONTRAST_PAIRS`, light and dark,
    both apps byte-identical. Each pair is the 7.21 delivery fill and its text, so no new hue is invented (a test checks the pairs
    are 4.5:1).
25. **Refresh.** Monitoring reads again every 60 s while the date is today, with a "Pause auto-refresh" toggle; a past date is not
    refreshed. A read that fails keeps the last rows and says so.
26. **Navigation.** Left menu: Monitoring under Overview, Exception manager under Operate. Routes `#/monitoring` and `#/exceptions`.
    The Operations overview links to both.
27. **Roles.** Both reads are open to any backend role (as the feed page's exceptions are); the requester gets 403. Buttons:
    Propose fixes and Rerun for a data steward; Approve selected for a data steward or data owner.
28. **No commit-visibility test** (the memory rule: one per *committing* endpoint): both new endpoints only read, and the actions
    are the existing endpoints, already covered in `tests/test_api_exceptions.py`.
29. **Cost.** The reads walk the held loads and call the existing `load_exceptions()` for each, so the number of queries grows with
    the number of held loads (a handful in the PoC); `# shortcut:` comment, upgrade to one SQL pass if a feed holds hundreds.
30. **Dev ports** 8000, 5173 and 5174 were free when the phase began (checked with netstat); the stories use their own ports. If one
    is busy when a story runs, stop and ask.

**Ask: Q1** (4), **Q2** (12), **Q3** (18). I proceed on the stated defaults; a different answer changes one function each.

## 2. Tasks (one commit each, failing test first)

- **T1 Exception manager API.** `core/steps/exception_manager.py` (`managed_groups`, `group_status`, `list_exceptions`), a
  small public `all_groups()` in `core/steps/exceptions.py`, `GET /api/amaze/exceptions`. Tests: `tests/test_exception_manager.py`
  (every status from real rows, the filters, the paging, the counts, the next decider) and `tests/test_api_exception_manager.py`.
- **T2 Exception manager page.** `ExceptionManagerView.tsx` (filters, chips, DataGrid, group detail with the rule's Show rows,
  bulk actions per load, per-feed outcomes, Open feed). Vitest.
- **T3 Monitoring API.** `core/steps/monitoring.py` (`monitoring_for`, `severity_of`, `recent_alerts`), `GET /api/amaze/monitoring`.
  Tests: `tests/test_monitoring.py`, `tests/test_api_monitoring.py`.
- **T4 Monitoring page.** `MonitoringView.tsx` (counts, filters, date, auto-refresh, links to feed sections, recent alerts),
  the deep link in `App.tsx` and `FeedView.tsx`, the colours in `theme.ts` (both apps). Vitest, `test_ui_shared_look.py`.
- **T5 Navigation and docs.** Menu, Operations overview links, `docs/demo.md`, the demo story, CLAUDE.md, `ui-polish.md`.

## 3. Out of scope

A new "Propose fixes for these groups only" endpoint; a server bulk endpoint; paused feeds on Monitoring; time-travel of fix and
drift states for a past day; notifying anyone from these pages; exporting; a schedule editor (the feed page's).

## 3b. Outcome (what differs from the plan above)

- **Added to T1 after T3 needed them:** `ManagedGroup` also carries `received_at` (its load's) and `group_state` (its own 7.14 state
  before reruns), and `exception_manager.Lineage` is the one rerun-lineage helper both pages use; `exceptions.all_groups()` is the
  public name of the former private `_all_groups()`. `tests/configured.certified_load()` takes an optional `arrival_detail`.
- **Assumption 16:** the delivery status `not_due` was added (the owner's list has none for "no delivery was due that day").
  A past day shows the schedule as it is now, not the version in force then.
- **Found by the demo story, fixed in T5 (each with a failing test first):** the per-feed results vanished when the refreshed list
  was empty; the buttons were enabled before the refreshed list had landed, so an action could run on rows that did not yet show
  their new fixes; and resolved groups being hidden by default left the rerun without rows to select (a hint now says to choose the
  resolved chip). The story's feed has four held loads, so "select all" reran four loads; two story assertions were relaxed to
  "at least one" (held loads, audit rerun rows).
- **Load filter (owner's follow-up before merge):** `GET /api/amaze/exceptions?load=<id>` and `counts.by_load` (feed, received date,
  the go-live code version the load ran under); the page's Load select lists them oldest first. Rerun acts only on the loads of
  the selected groups (a test confirms it). The demo story now filters to the newest held load, so its two checks are exact again:
  "Rerun released: trust 97.1 (it was 88.6); 6 rows waived" and exactly one "rerun of load" audit row. The feed page's own
  Exceptions section has one end-to-end component test (propose, approve, rerun).
- **The demo story no longer exercises the feed page's own Exceptions section end to end** (the manager does the same path); that
  section keeps its component tests and the story opens it through the deep link.
- No migration, no guard changed, no model call added. Q1 to Q3 were taken on their defaults.

## 4. Done when

`pytest -q -n 6`, both UI suites and all three Playwright stories pass; `docs/demo.md` covers 7.24. Push `phase-7.24`; do not merge.
No migration to run.
