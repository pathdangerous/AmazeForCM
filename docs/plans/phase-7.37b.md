# Phase 7.37b — Recognise a security by any identifier; a person decides each conflict

Branch `phase-7.37b` from `main` `6fdefe9`. **No model call in mastering or matching**: deterministic code. Migration
`0056`. Owner ask (Bhupen): "I don't want you to create a security today if that already existed."

## 1. What exists (7.37a)

- `core/steps/mastering.py` masters a released load of the master source in its own transaction after the release: a
  security is recognised only by `securities.provider_id` (the FIGI); a new FIGI gets the next `AMZ` ID. The cross-reference
  (`security_xref`) holds each section A value when new or changed; the latest per security and type is current.
- `fixtures/masters/bbg_sections.json` names the glossary element each column is read by (`elements`); mastering reads the
  load's `standard_records` by it.
- The seed glossary has 97 elements; the mock maps a column only when exactly one candidate scores 1.0.

## 2. Assumptions (none changes the scope)

**T0**
1. The eight columns map to their seed element through an **alias**: each mnemonic in lower case is added to that element's
   aliases (`figi` + `id_bb_global`, `sedol` + `id_sedol1`, `issuer_lei` + `id_lei`, `exchange_mic` + `id_mic_prim_exch`,
   `instrument_type` + `security_typ`, `asset_class` + `market_sector_des`, `currency` + `crncy`, `price_currency` +
   `quote_crncy`). Without it the mock cannot map them (no shared words). Measured before any code, in memory: all 69 columns
   map to the intended element; `test_demo_data_scores.py`, `test_demo_reference_rule.py`, `test_demo_bbg_scores.py`, the
   D8 tests and `test_evaluation.py` pass unchanged (`62 passed`). `currency` and `exchange_mic` then have 4 aliases: the
   seed test's "2 to 3 aliases" names these two as exceptions.
2. The section map's `elements` gains the eight; the provider id (`ID_BB_GLOBAL`) is now read by `figi`. A BBG feed
   onboarded under 7.37a mapped to the removed keys: it must be onboarded again (the demo reset does that).

**T1**
3. Checked: `ID_ISIN` (ISO 6166 Luhn), `ID_CUSIP` (check digit), `ID_SEDOL1` and `ID_SEDOL2` (weights 1,3,1,7,3,9, no
   vowels), `ID_LEI` (ISO 17442 mod 97), `ID_BB_GLOBAL` (FIGI shape: two letters or digits, `G`, eight consonants or digits,
   a digit). Pure code, `core/steps/identifiers.py`. Other section A values are not checked.
4. **Marked invalid**: the new nullable column `security_xref.invalid_reason` (migration 0056): NULL for a valid or unchecked
   value, else the reason. Matching checks every value it uses, stored or incoming, with the same code, so a 7.37a row with
   no mark is judged too. The Masters page shows "invalid" and the reason.

**T2**
5. The steps and what they read: (1) `securities.provider_id` = the record's `ID_BB_GLOBAL`, **as delivered** (decided while
   building T2: it is the provider's own key from 7.37a, not a matching identifier; were it skipped when invalid, a security
   whose FIGI fails the shape would miss itself on every load and its next load would break the unique provider id); (2) a current, valid xref
   `ID_BB_GLOBAL` of a security; (3) current valid `ID_ISIN` and current `ID_MIC_PRIM_EXCH`, both equal; (4) current valid
   `ID_SEDOL1`; (5) current valid `ID_CUSIP` and the current `security_master` field `COUNTRY`, both equal. A step needs every
   value it uses to be present and valid in the record, else it is skipped.
6. **Decision rule**: every step is run; a step that finds more than one internal ID, or two steps that find different
   ones, is a conflict; otherwise the one ID found (if any) is the security, and a record that finds none gets a new ID. The
   first step that found it is recorded as how it was recognised (`matched_by`).
7. A record recognised by step 2 to 5 adds its identifiers to that security's xref (a new FIGI included); the security's
   `provider_id` stays the first FIGI (unique per provider, 7.37a).
8. Two records of one load that resolve to the same internal ID: the first in row order is mastered, the later one is a
   conflict (it names that security and itself), so nothing is overwritten silently.
9. A conflict's record is not mastered; the securities it names are **not** marked "not in latest load" by that load (they
   are in doubt, not gone).
10. Counts: `Mastered` and the API report `conflicts` (read from `match_conflicts`); `mastering_runs` is unchanged.

**T3**
11. `match_conflicts` (append-only): the load, feed, row number, provider id, the record's values by mnemonic, `pointed`
    (each step: its identifiers and the internal IDs found), `options` (the internal IDs named, sorted) and `new_allowed`
    (false when the record's FIGI already is a security's `provider_id`: a new security would need it, and it is unique).
12. `match_conflict_decisions` (append-only): one per conflict (unique), `decision` `same_as` or `new_security`, the
    `internal_id` (the chosen one, or the one created), `decided_by`, `created_at`. Guards: `same_as` names one of the
    conflict's options; `new_security` names none of them and needs `new_allowed`; one decision per conflict; both tables
    deleted with their feed. Typed: `conflict_decided`, `conflict_already_decided` (409), `choice_not_offered` (422),
    `conflict_not_found` (404).
13. **Deciding masters the record as of its load**: Same as X adds the record's identifiers to X's xref and writes a version of
    a section table only where its values differ from X's current ones; New security creates the next ID from the record.
    Locks: the feed row, the advisory lock `amaze_security_master`, then the decision is read. A conflict should be decided
    before a later load changes the same security (the list shows each conflict's load); later loads are not replayed.
14. The security's page lists the decisions that named it (decision, who, when, the load) under its events.
15. Routes: `GET /api/amaze/masters/conflicts?status=open|decided`, `POST /api/amaze/masters/conflicts/{id}/decision`
    (`backend_team`); every backend role reads.

**T4–T5**
16. `Match conflicts` is the nav item `conflicts` (`#/conflicts`) beside `masters` in the Masters group, for the full menu and
    both personas.
17. v3 is built from v2: securities 30 and 60 (v1 rows, both still in v2) get a new FIGI and keep everything else; a new row
    copies a non-US security with the same ISIN on another MIC and its own FIGI, SEDOLs, CUSIP, CINS, ID_BB_UNIQUE and ticker
    (a new ID: no step finds it); a new row with its own FIGI carries the ISIN and MIC of one security and the SEDOL1 of
    another (a conflict). Its trust score and mastering counts are measured and pinned in `tests/test_demo_bbg_v3.py`.

## 3. Migration 0056

`security_xref.invalid_reason` (text, NULL or non-blank); `match_conflicts`; `match_conflict_decisions`; guards as in 11 and
12 (released load of the row's feed, like 0055); `amaze_delete_feed()` new version (decisions, then conflicts, first).
Downgrade stops while a conflict or an invalid mark exists.

## 3b. Measured

- T0, with the files: `tests/test_demo_data_scores.py`, `tests/test_demo_reference_rule.py`, `tests/test_demo_bbg_scores.py`,
  `tests/test_evaluation.py` and the D8 tests pass unchanged; no D8 outcome changed.
- v3 (`tests/test_demo_bbg_v3.py`): 103 rows, `one_row_per_isin` flags 4 (the second listing and its London line, the
  conflict's record and the security whose ISIN it carries): trust 96.1, released; 102 mastered, 1 new ID, 3 versions,
  none gone; one conflict (row 103, two securities named, New security offered).

- Intermittent, found by the finish runs:
  - The PoC story failed once, right after the full suite; its details were overwritten by the next run, and it passed the
    four runs after it. Cause not found; no change made.
  - `apps/backend-ui/src/App.test.tsx`, "the dev-user select lists the stubbed users": failed 2 of 6 suite runs at 1027 ms,
    the default 1 s wait. It is the file's first full App render while 74 files run in parallel. Its two first-render waits
    now allow 5 s (what it checks is unchanged); four suite runs after it passed.

## 4. Tasks

T0 seed glossary and section map; T1 `core/steps/identifiers.py` and the xref mark; T2 matching in `core/steps/mastering.py`;
T3 decisions (`core/steps/match_conflicts.py`, routes, `ConflictsView.tsx`); T4 menus; T5 demo file, scores test, local script
and zip. Each test first, RED then GREEN.
