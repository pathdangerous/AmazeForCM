# Phase 7.36e: one lock order at Profile, clock-free SLA tests, timing tests outside the pool

Branch `phase-7.36e` from main `02bc7b7`. No model call, no migration.

## T1: locks at the Profile step, in the order taken

**Feed page sign-off** (`sign_off()`), unchanged: source lock, feed row, summary proposal row; for `rejected` then the
onboarding row, its job row, each requirement in id order.

**Approve & next at Profile, before:** feed row, onboarding row, each profile action's proposal row, **source lock**
(inside `sign_off()`, too late: the deadlock), summary proposal row; then as above, and `register_feed()` (rows already held).

**After:** source lock, feed row, onboarding row, action proposal rows, summary proposal row, then (rejected) job row and
requirements in id order.

- The fix is in `lock_onboarding()` (was `_locked()`), which every onboarding action starts with: it takes the source lock
  first. So the same order holds for the other steps' actions, and `decide_summary()` needs no source lock of its own.
- The item decision route locked the onboarding row *before* the feed row (a profile action decided at Profile: onboarding
  row, then feed row, proposal row), the reverse of the order above. It now calls `lock_onboarding()` too.

**Test:** 20 rounds, a new feed each, Approve & next and a feed-page sign-off at once through the API on committing
sessions. Each request waits (0.5 s at most) after its first lock for the other, so a wrong order deadlocks every time.
The page signs off `rejected`: with `meets` both can rightly succeed (Approve & next registers a feed signed off on the
page), so only `rejected` has one winner. Who starts first alternates.

## T2: no wall clock in the SLA, delivery and dependency tests

Only a `now` compared with the real go-live time depends on the time of day. Python freezing would not move Postgres's
clock, so the tests set the go-live's own time:

- `test_sla_check.py`: `NOW` is 2026-11-02 at `SLA_TEST_NOW` (default 06:25), `live_feed(..., live_at=NOW)` stamps the
  go-live with it, and `next_due()` is the first 06:30 after `NOW`. The tests that judge only against a load's own stored
  time are unchanged. `test_dependency_retry.py`'s late breach uses the same.
- `test_dependency_waits.py`, `test_monitoring_dependencies.py`, `test_dependency_delete.py`: fixed instants.
- `test_api_deliveries.py`: the route has no `now`, so the deliveries module's clock is patched.
- Not changed (found by the grep, not SLA, delivery or dependency tests): `test_api_monitoring.py`, `test_monitoring.py`,
  `test_audit_schedule.py`, `test_demo_history.py`, `test_port_scheduler.py`, `test_schedule_step.py`.

## T3: wall-clock limits

A `within(elapsed, limit)` fixture asserts a limit only outside an xdist worker; the tests are marked `serial` and
`pytest -q -m serial` is the run that checks the limits. `pytest -q -n 6` still runs them for what they compute.

- `test_s00_intake.py` (100,000 rows, 20 s), `test_intake_csv.py` (100,000 rows, 10 s), `test_intake_xlsx.py` (5,000
  rows, 10 s): CPU time, slower beside five busy workers.
- `test_engine_sandbox.py` (a 0.2 s rule stopped within 3 s) and `test_concurrency.py` (a held fetch and a pick within
  5 s): bounds on being stopped or not blocked; a busy machine delays both.
- `test_port_scheduler.py` asserts a lower bound ("never before the delay"), which load cannot break: unchanged.
- A guard test fails if a test file asserts an elapsed limit without `within`.

## Files

`core/steps/onboarding.py`, `apps/api/routers/onboarding.py`, `pyproject.toml`, `tests/conftest.py`,
`tests/test_lock_order_profile.py` (new), `tests/test_wall_clock_limits.py` (new), the test files named above,
`CLAUDE.md`, this plan.
