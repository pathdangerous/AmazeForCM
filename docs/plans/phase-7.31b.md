# Phase 7.31b — Escalation to both sides, Schedule & SLA during onboarding, the onboarding summary to stakeholders

Branch `phase-7.31b` from `main` `578071d`. **No model call.** Migration `0053`. Owner ask (Bhupen): escalations reach the
provider's people as well as ours; the schedule, SLA, escalation and dependencies are set in one place during onboarding; the
people a feed is for hear when it is onboarded. **No message leaves the system:** a send to someone outside the app is recorded
(channel `external_pending`), never delivered. `NOTIFY_PROVIDER` stays `inapp`.

## 1. What exists today (read from the code)

- **7.31 SLA.** `sla_configs` (one version per change) and `sla_levels` (event, level, minutes, `recipients text[]` of backend user
  ids; unique `(sla_config_id, event, level)`). `trg_sla_levels_a_guard` (`amaze_guard_sla_level()`): the config is the feed's
  latest, the level is the previous level of that config and event + 1, level 1 at 0 minutes, then strictly more, at least one
  non-blank recipient, `running_long` needs `running_long_minutes`, no `late` on a one-time feed. `escalation_sends` is unique
  `(breach_id, level)`; `amaze_guard_escalation_send()` needs level n-1 of the breach first and refuses a closed breach.
  `core/steps/sla_check.py` `_send()` writes the send row, then tells each recipient in-app. `core/domain/sla.py` `SlaInput`
  validates the ladders before anything is written.
- **7.21 schedule.** `POST /api/amaze/uploads/{id}/confirm` already requires "Recurring feed or one-time load?" and writes the
  feed's schedule version 1 in the same transaction, so every uploaded feed reaches the onboarding with a schedule.
  `POST /api/amaze/feeds/{id}/schedule` writes the next version.
- **7.32a dependencies** (`GET/POST /api/amaze/feeds/{id}/load-dependencies`) and **7.35 file-name pattern**
  (`GET/POST /api/amaze/feeds/{id}/file-pattern`) are set in the feed page's Schedule section, each by its own panel
  (`DependenciesPanel.tsx`, `FilePatternPanel.tsx`) that reads and writes its own endpoint.
- **The onboarding** (`core/steps/onboarding.py`): `ONBOARDING_STEPS` (`core/domain/onboarding.py`) is the order; the database
  checks the set of names (`ck_onboarding_sessions_current_step`, `ck_onboarding_events_step`, `ck_onboarding_jobs_step`) and
  `amaze_valid_step_states()` requires exactly the nine keys in `step_states`. Every step but `first_load`/`product_ready` has an
  agent job queued when it is entered. `decide_go_live()` (`core/steps/s11_go_live.py`) is the one place a go-live is approved
  (the onboarding's go-live step and the feed page both call it).
- **The completion report** (`core/steps/completion.py`, 7.12) is read only; its `words` are its summary in sentences.
- **Identity**: `fixtures/dev_users.json`; Olive (`dev-operator`) holds `backend_team`.

## 2. Assumptions (none changes the scope)

1. **No model call, no proposal, no `proposal_log` row** anywhere in this phase. Contacts, ladders and stakeholders are a
   person's settings (like 7.21, 7.31, 7.32a, 7.35); each test that writes one asserts `proposal_log` is untouched.
2. **Contacts** are one append-only table `contacts`: `contact_id` (stable across versions), `version`, `name`, `email`,
   `organisation`, `side` (`receiver` = us, `sender` = the provider), `user_id` (optional), `decided_by`, `created_at`. The guard
   needs `version` = the contact's previous version + 1 (the first is 1). An edit is a new version carrying every field. There is
   no delete. A send reads the contact's **latest** version (its current email and user).
3. **Email shape**: one `@`, no blank, a dot after the `@` (`^[^@\s]+@[^@\s]+\.[^@\s]+$`), in the domain model and in a CHECK.
4. **A contact's user id** must name an existing user of the Identity port (either app). The database does not know the users, so
   the step checks it (typed `unknown_user`, 422), as 7.31 checks a level's users.
5. **Contacts page**: under Govern, listed by every backend role, added and edited only by `backend_team` (403 otherwise).
   `GET /api/amaze/contacts` (`contacts_listed`), `POST /api/amaze/contacts` (`contact_saved`, version 1),
   `POST /api/amaze/contacts/{contact_id}` (`contact_saved`, the next version; `contact_not_found` 404).
6. **Ladders for both sides.** `sla_levels` gains `side` (`receiver` | `sender`, default `receiver`) and `contacts uuid[]` (default
   empty). A level names users, contacts or both; at least one in all. The 7.31 rules hold per config, side and event. The
   sender side is optional; so is the receiver side (7.31 already allows an event with no level). A ladder may name any contact,
   whatever the contact's side (the side of a contact is what it is; the panel lists the side's own contacts first). Users on
   either side are checked as in 7.31 (backend users). `SlaInput` keeps its 7.31 shape for the receiver side and gains
   `sender: {late, failed, running_long}` (optional), so a 7.31 body is still valid and means receiver-only.
7. **Sends.** `escalation_sends` gains `side` (default `receiver`) and `contacts uuid[]` (default empty); its unique key becomes
   `(breach_id, side, level)` and the guard's "level n needs level n-1" is per side. For each contact on a sent level: a contact
   with a user id is told in-app (that user), one without is recorded with channel `external_pending` and the contact's email.
   Each contact send is one row of the new append-only `message_sends` (below), written in the same transaction as the send row.
   Users named directly are told in-app exactly as in 7.31 and get no `message_sends` row, so a 7.31-era configuration writes the
   same rows and notifications as before. A sender-side notice's subject says so: `SLA <event> level <n> (provider side): <code>`;
   the receiver side keeps the 7.31 subject.
8. **Monitoring** keeps "SLA <event> open at level <n>" with n = the highest **receiver-side** level sent (the 7.31 meaning); a
   breach with only sender sends shows its highest sender level. Nothing else in Monitoring changes.
9. **`message_sends`** (append-only, has a `feed_id`, deleted with the feed): `reason` (`sla_escalation` | `onboarding_summary`),
   `escalation_send_id` (the first reason) or `go_live_id` (the second), `user_id`, `contact_id`, `channel` (`inapp` |
   `external_pending`), `email`, `subject`, `body`, `link`. Checks: `external_pending` has a contact and an email and no user; `inapp`
   has a user. Unique: one per escalation send and contact; one per go-live and contact; one per go-live and user named directly.
   The feed page's SLA breach list shows each send's contacts with their channel (and email for `external_pending`).
10. **Schedule & SLA, an onboarding step** (key `schedule`, label "Schedule & SLA") after Rules and before Go-live. It has no agent
    and no job: entering it sets it `ready`. Its panel is the feed page's own panels, on the same endpoints and tables: the schedule
    (wait period included), SLA and escalation (both sides), load dependencies, the file-name pattern (drop-folder feeds only) and
    stakeholders. Nothing is stored twice.
11. **Done when a schedule exists.** Because confirm already writes version 1 (section 1), an uploaded feed's step can be completed
    at once; a person still presses Approve & next on it, and may change the schedule there first (a new version). With no
    schedule, Approve & next is refused with typed `schedule_not_set` (409) and the footer says why. The step lists what is not
    set among the optional parts (`StepInputs.not_set`: "SLA", "Load dependencies", "File-name pattern" for a drop-folder feed,
    "Stakeholders"). Moving the schedule question out of confirm is **not** done (it would change 7.21's contract; a follow-up).
12. **Old sessions never need the step.** A session made before 0053 has no `schedule` key in `step_states`; the onboarding skips a
    step its session does not have (Rules goes straight to Go-live) and the stepper shows its nine steps. `amaze_valid_step_states()`
    gets a new version that accepts the nine keys, with or without `schedule`. A session made after 0053 has ten.
13. **Go-live refused until the step is done.** `decide_go_live()` raises `ScheduleNotSet` (typed `schedule_not_set`, 409) when the
    feed's onboarding session has the `schedule` step and it is not `done`, before anything is written. A feed with no session
    (the workbench path, the PoC story) or an older session goes live as before.
14. **Back.** Schedule & SLA is not a Back target (it has no agent to run again). Back to an earlier step marks it stale like any
    later step; it is entered again (`ready`) on the way forward.
15. **Stakeholders** (`feed_stakeholders`, append-only, versioned per feed: `users text[]`, `contacts uuid[]`, `decided_by`): any
    user of the Identity port (a requester too: they are who the feed is for) and any contact. Set by `backend_team`
    (`GET/POST /api/amaze/feeds/{id}/stakeholders`: `stakeholders_shown`, `stakeholders_not_set`, `stakeholders_saved`; 422
    `unknown_user`; the database refuses an unknown contact). An empty version clears them. Shown on the feed page (Schedule
    section) and in the step.
16. **The onboarding summary** is sent by `decide_go_live()` when it approves, in the same transaction, after the go-live row:
    each current stakeholder gets subject `Onboarded: <code>`, body the completion report's `words` and "Open the feed: <link>",
    link `#/feed/<id>`. A user, or a contact with a user id, is told in-app; a contact without one is recorded `external_pending`
    with its email. One `message_sends` row per stakeholder per go-live (the unique keys); a second go-live is a new go-live row,
    so it sends again; a rejection writes nothing. A user who is also a contact's user is two stakeholders and hears twice.
17. **Who reads the sends:** every backend role (they are on the feed page). The `external_pending` rows are listed per feed in the
    SLA breach list (escalations) and under Stakeholders (summaries).
18. **Delete.** `amaze_delete_feed()` gets a new version (from 0052's text) that deletes `message_sends` (first: it points at go-lives
    and sends) and `feed_stakeholders`. `contacts` has no feed and is kept.
19. **The demo.** Part 1 (prices): Riley is a stakeholder, set in the step; Riley's bell has "Onboarded: syn_eod_prices" after
    go-live. Part 7 (bonds): Olive adds one provider contact (sender side, no user) on Contacts; in the bonds' Schedule & SLA step
    she sets Failed with level 1 Eden at 0 minutes, level 2 Olive at 1 minute, and the sender side level 1 the provider contact.
    The held v2 then pages Eden, records the provider's message as "external, not sent", and pages Olive a minute later
    (`tests/test_demo_sla.py` follows it). The script's header and Part 0 name this branch and 0053.

## 3. Migration 0053 (every guard or check that changes is listed)

New tables, each append-only (`amaze_refuse_update_delete()`, `amaze_refuse_truncate()`; a DELETE only inside
`amaze_delete_feed()` for the two with a `feed_id`):
- `contacts` + `amaze_guard_contact()` / `trg_contacts_a_guard` (version = previous + 1 per `contact_id`); checks: email shape,
  side, non-blank name, organisation and decided_by, `user_id` NULL or non-blank.
- `feed_stakeholders` + `amaze_guard_feed_stakeholders()` / `trg_feed_stakeholders_a_guard` (version = previous + 1 per feed; every
  contact exists; no blank user).
- `message_sends` + `amaze_guard_message_send()` / `trg_message_sends_a_guard` (the escalation send or go-live is of the same feed;
  the contact exists), its checks and three partial unique indexes.

Changed (each the least change; old rows stay valid):
1. `sla_levels`: columns `side` (NOT NULL DEFAULT 'receiver', check) and `contacts` (uuid[] NOT NULL DEFAULT '{}').
   `ck_sla_levels_recipients` from `cardinality(recipients) >= 1` to `cardinality(recipients) + cardinality(contacts) >= 1`.
   `uq_sla_levels_sla_config_id_event_level` replaced by `uq_sla_levels_sla_config_id_side_event_level`.
2. `amaze_guard_sla_level()` new version: the previous level is looked up per side; "at least one recipient" counts users and
   contacts; every contact exists. Everything else unchanged.
3. `escalation_sends`: columns `side` and `contacts` as above; `ck_escalation_sends_recipients` as above;
   `uq_escalation_sends_breach_id_level` replaced by `uq_escalation_sends_breach_id_side_level`.
4. `amaze_guard_escalation_send()` new version: "level n needs level n-1" is per side. Everything else unchanged.
5. `amaze_valid_step_states()` new version: the nine 0024 keys required, `schedule` optional (nine or ten keys, no other key).
6. `ck_onboarding_sessions_current_step` and `ck_onboarding_events_step`: the nine names plus `schedule`. (`ck_onboarding_jobs_step`
   is unchanged: the step has no job.)
7. `amaze_delete_feed()` new version (section 2, assumption 18).

No guard is loosened beyond the above. Downgrade stops, naming 0053, while any contact, stakeholder, message send, sender-side or
contact-naming level or send, or a session with the `schedule` key exists. PostgreSQL 14 features only.

## 4. Tasks (test first; RED then GREEN pasted in the report)

- **T1 Contacts.** Migration 0053 (all of it, so the tests of T2 to T4 have their tables), `ContactRow`, `ContactRepository`,
  `core/domain/contacts.py`, `core/steps/contacts.py`, `apps/api/routers/contacts.py`, the Contacts page under Govern.
  Tests: the version guard (database); the email shape (domain and database); an edit is version + 1; a contact with a user id
  must name an existing user (422 `unknown_user`, nothing written); 403 for a non-backend-team user.
- **T2 Ladders for both sides.** `core/domain/sla.py` (sender side, contacts on a level), `SlaRepository`, `core/steps/sla.py`
  (contacts exist; users as before; breaches carry their contact sends), `core/steps/sla_check.py` (`_send()` per side; contact
  sends), the SLA panel (sender side, contacts, external sends shown).
  Tests: a sender ladder sends level by level beside the receiver ladder; two checks at once send once per side and level; the
  `external_pending` row shows on the feed page's SLA answer; a 7.31-era configuration behaves exactly as before (same rows, same
  notifications, no `message_sends`); the database refuses a gap per side and allows the same level number on both sides.
- **T3 Schedule & SLA as an onboarding step.** `core/domain/onboarding.py` (the step), `core/steps/onboarding.py` (enter without a
  job, skip when the session lacks it, Approve & next needs a schedule, `not_set`), `decide_go_live()` (`ScheduleNotSet`),
  stakeholders (`feed_stakeholders`, `core/steps/stakeholders.py`, the endpoints, `StakeholdersPanel.tsx`), the step's panel
  (`steps/SchedulePanel.tsx`), the stepper label.
  Tests: the stepper order (ten steps, `schedule` after `rules`); Approve & next with no schedule is `schedule_not_set`; go-live
  refused until the step is done (`schedule_not_set`); an old session (nine keys) goes Rules → Go-live and its feed goes live and
  loads as before; stakeholders: versioned, unknown user 422.
- **T4 The onboarding summary to stakeholders.** `core/steps/stakeholders.py` `tell_stakeholders()`, called by `decide_go_live()`.
  Tests: users told in-app; an external contact recorded `external_pending` with its email; a second go-live sends again; a
  rejected go-live sends nothing.
- **Stories.** The operator story walks the new step (operator_flow.ts asserts it and its "not set" list); the demo story sets a
  stakeholder and a sender-side contact in the step (the contact made on Contacts first); the PoC story checks its feed (no
  onboarding session) still goes live and its feed page shows the stakeholders panel; the screens run repeats the PoC story's
  change. The workspace and screens shots run once with a throwaway `SHOTS_SET`, deleted afterwards. The local
  `Claude outputs/Amaze-demo-script-v3.md` follows assumption 19.

## 5. Out of scope

Real email or Teams (`NOTIFY_PROVIDER` stays `inapp`); fetching at each feed's own time; the as-of date as the business date;
moving the schedule question out of confirm; deleting a contact; a contact's side checked against a ladder's side.

## 6. Done when

`pytest -q -n 6`; `npm --prefix apps\backend-ui test`; the PoC story (`REQUIRE_FOUR_EYES=true`), the operator story, the demo
story and the screens run pass; `tests/test_demo_data_scores.py` passes unchanged. CLAUDE.md has a 7.31b entry;
`docs/ui-polish.md` has this phase's items. One commit on `phase-7.31b`; not merged, not pushed. Run `alembic upgrade head` on dev
and on Replit (migration 0053) after the merge.
