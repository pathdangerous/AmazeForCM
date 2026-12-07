# Phase 7.37d — One clock for today's date

Branch `phase-7.37d` from `b6b1c5f` (the tip of `phase-7.37c`; `main` is still `71d6c36`). No model call, no migration.

## 1. What was found before any code

**The five `date.today()` calls are real** and wrong on an IST laptop (a day ahead of UTC from 00:00 to 05:30 IST):

| Place | What `today` drives |
|---|---|
| `apps/api/jobs.py:248` `load_feed()` | the hypercare check in the load report (`_report_load`) |
| `apps/api/jobs.py:308` `rerun_held_load()` | the same, for a rerun |
| `apps/api/routers/amaze.py:708` go-live decision | `hypercare_until = today + HYPERCARE_DAYS` |
| `core/steps/onboarding.py:1101` the onboarding's go-live | the same |
| `core/steps/feed_page.py:549` feed page | `hypercare_active = today <= hypercare_until` |

None of the five decides whether a load is made. `grep` over `core`, `apps/api`, `ports` and `agents` found no other
`date.today()`, zone-less `datetime.now()` or `datetime.today()`.

**They are not why `test_demo_reference_rule.py` fails.** The dependency check already reads `datetime.now(UTC)`. Its
business date is 7.32a's design: the date of the due instant whose 7.21 span holds `now`. For the test's daily 06:30 UTC
schedule, the span of tomorrow's delivery starts at the midpoint, **18:30 UTC** (which is 00:00 IST: the coincidence that made
this look like a local-date bug). Computed with `due_instants()` and `_spans()`:

| `now` (UTC) | business date |
|---|---|
| 2026-12-07 18:29 | 2026-12-07 |
| 2026-12-07 18:31 | 2026-12-08 |
| 2026-12-07 19:00 | 2026-12-08 |

So from 18:30 to 24:00 UTC the prices feed needs the bonds released **on the next day**, the test's bonds were released today,
and no prices load is made. Proved by running the test inside that window with `TZ=UTC0` (local date = UTC date, which is all
the clock fix would do): it fails the same way.

## 2. The open decision (it changes scope)

The brief asks that at 2026-12-07 19:00 UTC "the dependency check, Load now and the go-live's hypercare date all use
2026-12-07" and that business dates keep "the rule they were designed with". Under 7.32a's rule the business date at that
instant is 2026-12-08. Both cannot hold. Options:

1. **Keep 7.32a's rule; fix the test** (it reads the wall clock, against 7.36e's own convention). Do the clock cleanup. The
   dependency check at 19:00 UTC stays 2026-12-08.
2. **Change 7.32a's business date** to the calendar date of `now` in the schedule's time zone. 19:00 UTC is then 2026-12-07
   and the test passes unchanged. A delivery rule changes, and 7.32a's tests need reading again.

**Decision (owner, 2026-12-08): option 1.** 7.32a stays as designed: the business date follows 7.21's delivery matching.
`test_demo_reference_rule.py` gets a fixed clock, as 7.36e did for the SLA tests, and a second case pins the designed
behaviour: at 19:00 UTC the dependency check waits for the next day. The five `date.today()` calls are still fixed through
one UTC helper, with the guard test.

**The first diagnosis (the brief's, and mine in the 7.37c plan) was wrong.** It was not local time against UTC. It was a test
reading the wall clock while 7.32a's business date moves to the next day at 18:30 UTC for a daily 06:30 feed. The
`date.today()` calls are a separate, smaller defect (hypercare dates).

## 3. T1 — one clock (needed under either option)

- `core/clock.py`: `now()` (aware UTC) and `utc_today()`. Tests set the clock by replacing `core.clock.now`.
- The five places call `utc_today()`. Rule per place:

  | Place | Rule |
  |---|---|
  | go-live decision (`amaze.py`, `onboarding.py`): `hypercare_until` | UTC calendar day |
  | load report and rerun report (`jobs.py`): still in hypercare? | UTC calendar day |
  | feed page (`feed_page.py`): `hypercare_active` | UTC calendar day |

  The phase 6 plan (assumptions 25 and 27) says "today" and names no zone; UTC is chosen here because the daily run (06:00
  UTC), reports and the audit are already UTC days.
- `apps/api/demo_history.py` had its own `utc_today()`; it now imports the shared one (one helper).
- Business dates (7.21, 7.32a) already come from aware UTC instants converted with `.astimezone(zone)`: no change.
- `core/engine/program.py` (the generated feed program) already uses `datetime.now(timezone.utc)`: untouched, so no feed's
  code hash changes.
- `tests/test_one_clock.py`: fails on a new bare `date.today()`, `datetime.today()`, `datetime.utcnow()` or zone-less
  `datetime.now()` in `core`, `apps/api`, `ports` or `agents`; the clock set to 2026-12-07 19:00 UTC gives 2026-12-07 for the
  go-live's hypercare date, the feed page and Load now's report.

## 4. Test changes

- `tests/test_demo_reference_rule.py`: the job's clock fixed at 12:00 UTC (a second apart per read, so the two loads keep their
  order); a second case pins that at 19:00 UTC a 06:30 feed waits for the next day. That case pins existing behaviour, so
  it had no RED.
- Tests that computed dates from the local clock would have broken from 00:00 to 05:30 IST once the product used UTC:
  `tests/configured.py` (`go_live()`'s `hypercare_until`) and `tests/test_repo_loads.py`'s assertion now use `utc_today()`.
- `tests/test_demo_history.py`: the "UTC day, not the laptop's" test sets `core.clock.now` instead of the module's
  `datetime`.
