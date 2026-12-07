# Phase 7.36c: deciding a profile summary in the onboarding

Branch `phase-7.36c` from main `b04d7bb`. No model call added. No migration: the `pre_accepted` event is already allowed
by `ck_onboarding_events_event`.

## The bug

A profile summary below `AUTO_ACCEPT_CONFIDENCE` needs a decision. `POST /onboardings/{id}/items/{proposal_id}/decision`
calls `decide_proposal()`, whose `_decide_by_kind()` has no `profile_summary` case: 404. Approve & next refuses while the
summary needs a decision, so the onboarding cannot go on.

## T1: Accept

- Accept is recorded with the mechanism `_step_items()` already counts: a `pre_accepted` event on the proposal, with the
  person as actor. No approval row and no `approved` event: the summary stays `pending`.
- It must stay pending: `sign_off()` decides it (0014) and refuses a decided one. Approve & next then signs off exactly as
  today (recommended outcome, its gaps) and registers.
- New `accept_summary()` in `core/steps/onboarding.py`: locks the feed row then the session row, then checks that the
  proposal is a pending item of the current step and that the person holds one of its approver roles (403).
- The item route reads the kind first and sends a `profile_summary` there. `POST /api/amaze/proposals/{id}/decision` is
  unchanged (sign-off is that page's way to decide a summary).
- Typed result: `summary_accepted`.

## T2: Reject. Stopped, needs a decision

The brief: Reject with a note is a rejected sign-off that ends the onboarding "as today's rejected sign-off does".
That is not how the code treats it:

- `sign_off(outcome="rejected")` rejects the feed (final) and releases its requirements. It knows nothing of onboardings.
- `onboarding_sessions.status` is only `active` or `done` (`ck_onboarding_sessions_status`); `done` is the finished path.
- `approve_and_next()` moves to Mapping after the profile step whatever the outcome. `_approve_profile()` only skips the
  registration. The Mapping job of a feed that is not registered cannot run.

So no onboarding has an end for a rejected profile. Not built. Until it is decided:

- Reject on a summary answers 409 with the reason, and writes nothing (it was 404).
- Accept on a summary that **recommends** `rejected` answers the same 409. Accepting it would let Approve & next reject
  the feed for good and then strand the onboarding on Mapping. (That recommendation always needs a decision:
  `confidence_of()` returns None for it.)

Options for T2:

1. A third session status `rejected` (migration: the status CHECK, plus whatever 0024's guard says about finishing), set
   in the same transaction as the rejected sign-off; the workspace shows it ended, with the reasons.
2. No migration: the session stays `active` on `profile`, the step is `failed` with the reasons as its message, and enter,
   approve and back are refused for a rejected feed. The onboarding list would still show it as active.

Recommended: 1.

## T3: no kind falls through

Kinds in `STEP_KINDS`: `profile_summary`, `profile_action`, `glossary_element`, `mapping`, `transformation`, `rule`,
`review_summary`. One walk of an onboarding approves a pending item of each through the item route and expects 200; the
test fails if `STEP_KINDS` gains a kind it does not decide. `profile_summary` Reject is checked for "not 404" (409 until
T2).

## Tests

`tests/test_onboarding_item_decisions.py` (new).

## Files

- `core/steps/onboarding.py`, `apps/api/routers/onboarding.py`
- `tests/test_onboarding_item_decisions.py`
- this plan, `CLAUDE.md`
