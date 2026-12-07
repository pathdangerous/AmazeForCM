# Phase 7.36d: a rejected onboarding

Branch `phase-7.36d` from main `e5e2158`. Takes option 1 of 7.36c's T2. No model call.

## Migration 0054

Only `ck_onboarding_sessions_status`: `active`, `done`, `rejected`. No trigger lists the session statuses
(`amaze_guard_onboarding_session()` only says which columns move), so no function changes. Downgrade stops while a
`rejected` onboarding exists.

## T1: the onboarding ends with the sign-off

- One place sets it: `sign_off()` (step 03), for outcome `rejected`, in its own transaction. All three ways go through
  it. It locks the feed's session if it is `active`, discards its queued or running job, marks the current step (always
  `profile`: later steps need a registered feed) `done`, sets `rejected`, and writes the event `rejected` with the reason.
- **Reject on the summary** (item route): signs off `rejected` at once with the note as the one reason. No note: 422
  (`SignoffDoesNotFit`, the rule `sign_off()` already has). The result is the existing typed `rejected` sign-off. The
  summary proposal is decided by D1 as today (approved when it recommended `rejected`).
- **Accepting a summary that recommends rejecting**: no longer refused. Accept works as in 7.36c (the person's
  `pre_accepted` event); the rejected sign-off is Approve & next's, as for every accepted summary. Approve & next then
  does not move on.
- **Feed page sign-off**: nothing to add, it is `sign_off()`.
- **No further action**: `OnboardingRejected`, 409, message `onboarding_rejected: Rejected: <reason>`, raised by
  `_locked()` (every step action) and by the three routes that do not use it (item decision, key policy, rule check).
- The workspace gains `rejected_reason` (the latest sign-off's reasons), `blocked_by` "Rejected: <reason>"; the page
  shows it and is read only. The list shows "Rejected".
- Pending profile actions of the feed stay as they are today after a rejected sign-off.

Assumption: sessions already left on Mapping by a rejected sign-off before this phase are not rewritten.

## T2: the summary card

- No Edit on a `profile_summary` (`isEditable()` already excludes it from its list; confirm by test).
- Its button's accessible name is "Accept". The other cards keep "Approve" (the stories find them by that name).
- A summary accepted by a person shows "Accepted by <name>" instead of "Pre-accepted". `OnboardingItem.accepted_by` is
  the actor of the `pre_accepted` event when it is not `system`.

## Files

- `migrations/versions/0054_rejected_onboarding.py`, `core/domain/onboarding.py`, `core/repositories/onboarding.py`,
  `core/repositories/errors.py`, `core/steps/s03_signoff.py`, `core/steps/onboarding.py`,
  `apps/api/routers/onboarding.py`, `apps/api/transactions.py`
- backend UI: `api.ts`, `WorkspaceView.tsx`, `OnboardingsView.tsx`, `steps/ItemCard.tsx`, `test/fixtures.ts` if needed,
  and tests
- `tests/test_onboarding_item_decisions.py`, `tests/test_migrations.py`, `CLAUDE.md`
