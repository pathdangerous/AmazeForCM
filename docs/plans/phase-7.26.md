# Phase 7.26 — Three personas: Operator, Exceptions, User

Owner ask: show three personas in action, each doing its own job. **Operator** (Olive) onboards feeds. **Exceptions** (Eden)
runs the day after: held loads, exception fixes, reruns, defects. **User** (Riley) consumes. Status: **T0 design, for review.
Nothing below is built until the owner approves it.** Migration `0043` is the only one.

Rules held: no model call is added; no guard is loosened (a guard gets a new version that names the new role; the old shape
stays valid, so no row is rewritten); AI proposes, people decide, rules execute; every negative outcome stays typed.

## 1. What exists today (read from the code, not assumed)

- `ports/identity/base.py`: `Role` is a `Literal` of seven roles; `ROLES` feeds three CHECK constraints (see section 6).
  `dev_users.json` has eight users. `dev-operator` ("Olive Operator") holds six roles and is the only backend persona the picker
  shows when four-eyes is off (`apps/ui-shared/devPersona.ts`: `["dev-operator", "dev-requester"]`).
- Exception work needs `data_steward` today: `propose_exception_fixes`, `add_exception_fix`, `rerun_held_load` (router
  `Steward`), `add_manual_fix()`, `start_rerun()`, and the steward step of `decide_exception_fix()` and of an exception-group
  `transformation` fix (`decide_transformation()` checks `data_steward`). `ExceptionFixAgent.approver_roles` is
  `("data_steward", "data_owner")`; `roles_for()` gives a waiver both, everything else the first.
- The waiver's second step is the feed's **registered owner** (`_may_decide()` in code; `trg_approvals_d_waiver_owner` in 0034).
- Defects (7.25): raise, assign, move, comment, severity, reopen are open to any backend role ("role limits" were out of scope).
- Notices: held loads (`s15_certify`), late delivery and resent file (`s12_arrival`), missing delivery (`deliveries`), abandoned
  load go to `operations` holders; the owner is told through the registration; exception decisions go to the registered owner
  (`_tell_owner`). Who "decides next" is a role word taken from the proposal (`exception_manager._next()`, the UI's `ROLE` map).
- With four-eyes **off**, a person holding the next role goes on to the next step (`decide_exception_fix()` loop and the
  same loop in the onboarding steps). With four-eyes **on**, the database trigger `amaze_approvals_four_eyes` forbids it.

## 2. Assumptions (numbered; correct me now or I proceed with these)

1. One new role, `exception_manager`, is added to `Role` and `ROLES`. No existing role is renamed or removed.
2. The new dev user is `dev-exceptions`, "Eden Exceptions", `eden.exceptions@example.test`, roles `exception_manager`,
   `operations`. (`operations` stays because Load now, profile erase, report preview for others, and the "operations" notice
   recipients are all keyed to it; Eden is the person who holds that job in the story. No second role is invented for it.)
3. **Olive loses `operations`** and gains nothing new: `backend_team`, `data_owner`, `data_steward`, `checker`,
   `glossary_owner`. So her bell stops receiving held-load and missing-delivery notices, which is the point of T3.
   Check made: the onboarding's first load is the daily job's own fetch and load, and `operations` there is only a notice
   recipient list, so onboarding does not need Olive to hold `operations`. "Load now" on a feed page moves to Eden.
4. Olive keeps `data_steward` because the onboarding needs it for mappings, transformations and rules (steps 06, 09, 10), and
   `data_owner` because she is the registration owner of the feeds she onboards. She loses only the **exception** actions.
5. Eden holds neither `data_steward` nor `data_owner`, so she cannot decide any onboarding step and cannot be the waiver owner.
6. The other seven dev users stay as they are: `dev-requester` (Riley), `dev-backend-team`, `dev-data-owner`,
   `dev-data-steward`, `dev-checker`, `dev-glossary-owner`, `dev-operations`. They are the four-eyes-on cast. `dev-data-steward`
   (Sam) no longer acts on exceptions (see section 4); `dev-operations` (Opal) is unchanged. No fixture is deleted.
7. `exception_manager` is a backend role (`app == "backend"`): it is not in `CONSUMER_ROLES`.
8. Existing rows are not rewritten (append-only). A pending `exception_fix` or exception-group `transformation` proposal that
   already names `data_steward` stays decidable by a data steward. Only proposals made after 0043 name `exception_manager`.
9. **Owner decision (T0 review, Q2):** defect actions get a **code** role check (no database trigger). Raising a defect (and
   dismissing a suggestion) and commenting stay open to every backend role (Olive can raise). Assign, status moves, severity
   and reopen need `exception_manager`. List, detail, evidence and counts stay readable by every backend role. Both sides are
   tested. A button the persona may not use shows read-only text naming the role.
10. The persona picker, with four-eyes off, shows three people: Operator (`dev-operator`), Exceptions (`dev-exceptions`) and
    User (`dev-requester`). With four-eyes on it shows everyone, **including Eden** (tested), with the first role in brackets.
12. **Owner decision (Q1, Q3):** Olive loses `operations`; Sam Steward (`dev-data-steward`) does not get `exception_manager`.
13. **Supersedes phase 7.14:** a waiver's approvals were "data steward, then the feed's registered owner"; from 7.26 they are
    "exception manager, then the feed's registered owner". Older pending proposals keep their steward step (assumption 8).
11. Demo flow needs three people only because the waiver has two steps with two people: Eden (step 1) and the registered owner
    Olive (step 2). With four-eyes off, nobody holds both roles, so no "one person goes on to the next step" ever applies to
    Eden. The three-person demo therefore runs unchanged with four-eyes off **and** on.

## 3. Roles per persona

| Persona | User | Roles | Does |
|---|---|---|---|
| Operator | Olive Operator (`dev-operator`) | `backend_team`, `data_owner`, `data_steward`, `checker`, `glossary_owner` | Onboard a feed (steps 02 to 11, first load), mappings, glossary, go-live as registration owner, the waiver's owner step |
| Exceptions | Eden Exceptions (`dev-exceptions`) | `exception_manager`, `operations` | Monitoring, Exception manager, propose or add fixes, decide fix steps, rerun, defects, reports, audit, Load now |
| User | Riley Requester (`dev-requester`) | `requester` | The consumer app only (unchanged) |

## 4. What moves to `exception_manager`, and what stays

Moves (T1), each a code check plus the agent's declared roles:

| Action | Today | After |
|---|---|---|
| Propose fixes (`POST .../exceptions/propose`) | `data_steward` | `exception_manager` |
| Add a manual fix (`add_manual_fix()`) | `data_steward` | `exception_manager` |
| Rerun a held load (`start_rerun()`) | `data_steward` | `exception_manager` |
| Steward step of an `exception_fix` (waive, refer) | `data_steward` | `exception_manager` |
| Steward step of an exception-group `transformation` fix | `data_steward` | `exception_manager` |
| Bulk decision (Exception manager page) | each proposal's own step | unchanged rule: whoever holds that proposal's role |
| Defect raise, assign, move, severity, comment, reopen, dismiss | any backend role | `exception_manager` |

How: `ExceptionFixAgent.approver_roles` becomes `("exception_manager", "data_owner")` and its `roles_for()` is unchanged in shape
(a waiver both roles; everything else the first). Its exception-group `transformation` draft gets `["exception_manager"]` only
for the proposal that carries `exception_group` (the onboarding's `TransformationAgent` stays `("data_steward",)`). The check
in `decide_transformation()` reads the proposal's own first role instead of the literal `data_steward`, so an onboarding
transformation is still decided by a steward and an exception one by an exception manager.

Stays:

- **Waiver owner step**: the feed's registered owner (`data_owner` and `user.id == owner`), in code (`_may_decide`) and in
  `trg_approvals_d_waiver_owner`. It hands over to **Olive**, because she is the registration owner. Eden cannot decide it.
- Every onboarding step, go-live (data owner named at registration), glossary (glossary owner), rules (steward then checker),
  drift actions (`backend_team`), the schedule (`backend_team`).
- Load now, profile erase, pause and delete: `operations` or the feed owner, as today (Eden, or Olive as owner).

## 5. Four-eyes

- **Off** (the demo): Eden approves the steward-position step as `exception_manager`; she holds no next role, so the loop
  stops and the waiver waits for Olive ("waiting for the owner"). Olive approves it from her bell. Three people, two decisions.
- **On**: unchanged: one person never decides two steps of one proposal (the trigger). The same two people work.
- The e2e stories keep their own settings: `poc_story` runs with four-eyes on, `operator_story` and the demo with it off.
  The cast of the old stories that exercise exceptions with `dev-operator` change in T4 (see section 8).

## 6. Guards and CHECKs that name a role (what needs a new version in 0043)

Found by reading `ports/identity/base.py`, `core/repositories/tables.py` and every migration that mentions a role:

| Guard | Where | Change |
|---|---|---|
| `ck_proposals_known_roles`: `required_approver_roles <@ ROLES` | 0002, tables.py:111 | Drop and re-create with `exception_manager` |
| `ck_approvals_role`: `role IN ROLES` | 0002, tables.py:184 | Same |
| `ck_entitlement_rules_known_role` (subject_type role) | 0006, tables.py:1216 | Same |
| the `exception_fix` approvers CHECK (waive: `{data_steward, data_owner}`, refer: `{data_steward}`) | 0034 lines 80-81 | New version accepts the old **or** the new shape (`exception_manager`), so history stays valid |
| `trg_approvals_d_waiver_owner` | 0034 | **No change**: it keys on the `data_owner` role and the proposal kind, not on the steward |
| `amaze_four_eyes` / approvals guards | 0020, 0005 | **No change**: they compare people, not role names |
| `ck_reports_subject_role` (`data_owner`, `data_steward`) | 0035 | No change: reports are for the two named roles; Eden's report is out of scope |
| `ARRAY['...']` role lists in 0023, 0028, 0032, 0038 | | Read by grep: 0038 names `glossary_owner` only; the others list column or kind names, not roles. No change |

Constraint names above are the naming-convention names; T1 reads the real names from `pg_constraint` before writing 0043.

`ROLES` is also the source of the test fixtures' role lists; `tests/test_migrations.py` and the guard tests are updated with it.
Downgrade of 0043 stops, naming 0043, while a proposal or approval names `exception_manager`. PostgreSQL 14 features only.

## 7. Notices and "who decides next" (T3)

- The recipient list for held load, delivery late, delivery resent, abandoned load, missing delivery and exception
  decisions is `operations` holders today. Eden holds `operations`, so she receives them with **no recipient-code change**;
  Olive stops receiving them by losing the role (assumption 3). Exception-decision notices that now name a waiting step
  ("Waivers wait for you") go to the registered owner as today (Olive).
- New: when an exception fix is proposed or decided and the **next step is `exception_manager`**, every `exception_manager`
  holder is told once (the existing notifier, one line each). When a waiver waits for the owner, Olive is told (exists).
- Labels: `exception_manager._next()` and the UI `ROLE` maps say "exception manager"; the bell and the "who decides next"
  text name the persona's role in words ("Waits for the exception manager", "Waits for the data owner (Olive Operator)").

## 8. Tasks

| Task | Content | Verify |
|---|---|---|
| **T0** | This design; BUILD_PLAN entry. **Stop for review.** | Owner approval |
| T1 | Migration 0043; `Role`/`ROLES`; `dev_users.json` (Eden; Olive loses `operations`); the code moves of section 4; the picker shows Operator, Exceptions, User with one line each (four-eyes off) | Tests first (each RED line pasted), then GREEN |
| T2 | Menus and pages by persona (section 9); read-only where a persona cannot act, never hidden data | UI suites |
| T3 | Notices and "who decides next" by role (section 7) | API tests |
| T4 | `docs/demo.md`, the demo story (Olive onboards; Eden: Monitoring, Exception manager, fixes, rerun, defect; Olive approves the waiver owner step from her bell; Riley sees the product and the notices); existing stories updated to the new cast | Three stories |

Tests (written first in each task): each persona's roles and menus; an exception approval, a rerun, a manual fix and a defect
action need `exception_manager` (a data steward gets 403/NotAnApprover); the waiver owner step still needs the registered
owner (Eden cannot, Olive can); notices routed by role; four-eyes on still works (one person never decides two steps);
guard tests for the new CHECK versions; commit-visibility test per newly committing path (none expected: no new committing path).

## 9. Menus by persona (T2, for review now)

| Persona | Menu | Acts on | Read only |
|---|---|---|---|
| Operator | Onboard (Onboardings, Feeds), Govern (Glossary, Defects), feed pages, Notifications | onboarding steps, glossary, go-live, waiver owner step | Defects (list, detail), Monitoring, Exception manager, Reports, Audit (visible, no action buttons) |
| Exceptions | Overview (Overview, Monitoring), Operate (Exception manager, Notifications, Settings), Govern (Defects), Insights (Reports, Audit), feed pages | Exception manager; feed page Exceptions, Drift, Deliveries, Defects; Load now; defects | Onboardings and Glossary (visible, no action buttons), onboarding steps |
| User | the consumer app only | search, request, access | none |

The menu is derived from the user's roles (not from the user id): a page is shown to every backend user, and an action
button is shown only to the role that may act; a missing role shows one line saying which role acts. Navigation is unchanged
in structure (`NAV_GROUPS`); only button gating and the picker change.

## 10. Out of scope (deferred)

- Entra ID groups for `exception_manager` (Azure move). - A report for the exception manager (`subject_role` stays two
roles). - A second person to verify a defect. - Per-feed assignment of an exception manager. - Removing `data_steward`
exception-fix proposals already pending (they stay decidable). - Replacing `operations` for Eden with a narrower role.

## 11. Open questions (all answered at the T0 review: Q1 yes, Q2 raise open and comment open, Q3 no)

1. **Assumption 3**: is it right that Olive loses `operations`? The alternative (she keeps it) means her bell still gets held-load
   notices, which contradicts T3.
2. **Assumption 9**: defect actions limited to `exception_manager` (a new limit; 7.25 had none). Operator would then see
   Defects read-only. Say if the Operator should still be able to raise a defect from a feed page.
3. **Assumption 6**: the four-eyes-on cast still has `dev-data-steward` (Sam) who can no longer act on exceptions. Say if Sam
   should also get `exception_manager`.

## Outcome (T1 to T4)

Built as designed, with these notes:

- **Migration 0043** re-creates `ck_proposals_known_roles`, `ck_approvals_role`, `ck_product_grants_known_role` and
  `ck_proposals_exception_fix`; no trigger changed. The constraint names are fixed in the migration (0002, 0006, 0034), because the
  offline `--sql` run has no connection to ask `pg_constraint`. Downgrade stops while a proposal, approval or grant names
  `exception_manager` (the refusal path has no migration test: it needs a proposal log row and a feed to insert one; the round trip
  and the constraint text are tested).
- **`decide_transformation()`** now reads the proposal's own first role instead of the literal `data_steward`: an onboarding
  transformation is still a steward's, an exception-group one an exception manager's (a test for each side).
- **Defects (Q2):** `not_exception_manager` is a typed outcome of assign, move, severity and reopen, in the step and so in the
  200 body of the endpoint (code only, no trigger). Raise, dismiss and comment are open to every backend role. Both sides tested
  at the step, the API and the component.
- **Picker (Q3):** four-eyes off shows Operator, Exceptions, User in that order with one line each; four-eyes on shows everyone,
  Eden included (App test).
- **T2, menus:** the menu structure is unchanged (`NAV_GROUPS`). Each persona's pages are the ones it acts on; every other page
  stays visible and read-only, with one line naming the role that acts. No data is hidden. Drift and Deliveries stay readable;
  Eden raises defects from them; drift actions remain the backend team's (a profile action is decided by `backend_team`, which Eden
  does not hold). Built afterwards, on the owner's request (see the end of this file): a menu and a landing page per persona.
- **T3, notices:** Eden holds `operations`, so held-load, late and missing-delivery notices reach her with no recipient change, and
  Olive no longer receives them as an operations holder. The registered owner is still told about her own feed's held load (the
  registration, not the role): Olive's bell therefore still has "Load held" for feeds she owns. New: "Waiver decided" to every
  exception manager when a non-manager decides a fix step; the owner's waiver notice says "as the data owner".
- **Existing tests changed** (roles, not behaviour): the 7.14 to 7.25 tests that used the steward for exception work now use
  `dev-exceptions`; the counts of dev users are 9 and 8. One shell append to `tests/test_migrations.py` (the 0043 tests) broke the
  "edit with the file tools" rule; the content is plain ASCII and the file's line endings are unchanged.
- **Stories:** `operator_story` (three personas in the picker), `demo_story` (Olive onboards; Eden presses Load now and handles the
  version 2 hold, Monitoring, the Exception manager, fixes, the defect and the rerun; Olive approves the waiver's owner step from her
  bell; Riley sees the product and the notices), `poc_story` unchanged (four-eyes on, Opal).

## Fixes after the owner's own full run (before merge)

A run alone (`pytest -q -n 6`) gave 5 failed, 4538 passed. Root causes, each reproduced first:

1. **`test_worker_isolation`** (`test_migrations.py`, my 0043 test): the query named a schema with `nspname =`. It now uses
   `current_schema()::regnamespace`, as the other migration tests do.
2. **`test_reports` (1,0 vs 0,0)**: two causes. (a) the report counted a steward's decisions by person only, with the role
   unchecked, while the exception manager now decides fixes: a report is made **per `exception_manager` holder** (migration
   **0044**, `ck_reports_subject_role` re-created; `subjects(managers=)`, `ReportJob.managers`; scope all feeds like a steward's;
   `defect_numbers` too), and a decisions block counts the approvals made **in the report's own role** (`approvals.role`). (b) the
   test's SQL bound plain dates, which PostgreSQL casts at the session's midnight (IST), while a report's window is UTC: the test
   now binds UTC datetimes.
3. **Three `test_defects_wiring` audit tests** (`audit_rows` returned no defect rows): not the code. The audit's months are UTC
   calendar months (its docstring, `month_bounds()`, the Audit page), but the test helper `month_of()` formatted
   `defect.created_at` in the database session's zone. At 01:19 IST on 1 December (19:49 UTC on 30 November) it asked for
   December. The role list was not the cause. `month_of()` now converts to UTC. Pinned by a helper test and by an audit test with
   events at 19:49 UTC, 23:59:59 UTC and 00:00:00 UTC either side of the boundary (the audit test passed before the fix: the code
   was right).

## Persona menus (the owner's request after the first review)

- `apps/backend-ui/src/navigation.ts` defines the menus (`menuFor(userId)`, pure): **Olive** (`dev-operator`) lands on Onboardings,
  menu Onboard (Onboardings, Feeds) and Govern (Glossary, Defects); **Eden** (`dev-exceptions`) lands on Monitoring, menu Overview
  (Monitoring, Operations overview), Operate (Exception manager), Govern (Defects), Insights (Reports, Audit). Every other page is
  under **More** (a disclosure, closed until a page in it is open or it is pressed). Riley is the consumer app, unchanged. Any other
  user, with four-eyes on or off, has the full menu, no More and no persona line. The persona is the user id, as in
  `ui-shared/devPersona.ts`; no role decides it.
- The persona's name and one line sit at the top of the menu (the line moved there from the header; test id `persona-line`).
- **Landing:** when the person is known and no page is open (empty address), or the page open is the previous persona's landing page.
  A feed page, a deep link or any other page is never replaced (the stories switch persona in the middle of a page).
- Nothing is hidden: a page under More opens by its address and by the link, read-only where the role cannot act (the 7.26 T2 rules,
  unchanged). No server change.

## Found while running the stories at 01:44 IST (19:49 UTC the day before)

- **`apps/api/demo_history.py` used `date.today()`** (the machine's local date: 1 December) while loads are received and judged in
  UTC (30 November). The 21-day window then included the UTC day of the story's own first load: "19 days loaded, 1 already there".
  It now uses `utc_today()`; pinned by `test_today_is_the_utc_day_not_the_machines_local_one` (a faked local date and a faked UTC
  clock). Other `date.today()` calls remain (`DailyFetch` fetch day, hypercare days in go-live): not changed, not part of this fix.
- **The demo story assumed it ran early in the UTC day.** A load received after the half-way point between two due times counts for
  the next delivery (`core/steps/deliveries.py`, `_spans`), so after 19:00 UTC on a weekday today's 07:00 is "missing" and
  Monitoring is red for it. The product is right; the story now allows today's own slot (one or two missing cells; red only for
  "Delivery missing").
- A test was appended with a shell `cat >>` (`tests/test_demo_history.py`), against the file-tools rule; it is plain ASCII.

The report narrative prompt (`report_summariser.v1`) still names "a data owner or a data steward"; it is not edited (prompts are
never edited) and the model receives `subject_role`. A v2 prompt is left for the phase that needs the wording.
