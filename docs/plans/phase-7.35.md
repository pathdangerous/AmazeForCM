# Phase 7.35 — A drop-folder file name with a date in it

Branch `phase-7.35` from `main` `11baf4b`. **No model call.** Migration `0052`. Owner feedback (Bhupen): "BBG security master
02-12-2026: that is how I will receive the file." A drop-folder feed's file name has a fixed part and a date part; the platform
takes the right file and knows which date it is for.

## 1. What exists today (read from the code)

- `ports/connectors/dropzone.py` is the one reader of a drop folder. `fetch()` takes the newest regular file by modification
  time (a tie: the name that sorts last); hidden, `*.tmp` and `*.part` files are never candidates. `stored()` (7.28b) counts the
  candidates and gives the newest modification time. `write_to_dropzone()` is the one writer: `<UTC stamp>_<safe name>`, where
  the safe name replaces every run of characters outside `[A-Za-z0-9._-]` with `_`.
- `fetch()` is reached only through `core/steps/s4_fetch.py`: `fetch_plan()` (read), `fetch_file()` (no database), `record_fetch()`
  (writes `source_fetches`). Its two callers are the daily job (`apps/api/jobs.py`: the daily fetch, Load now through the API, and
  7.32a's retried waits, which call the same fetch-and-load) and `apps/api/routers/consumer.py`. The 7.14 rerun reads the held
  load's stored file, not the folder.
- `stored()` is reached only through `core/steps/feed_page.py`: `stored_file_check()` (read) then `stored_file_waiting()` (no
  database). Its callers: the feed page's "!" on Load now (`apps/api/routers/amaze.py`), the SLA page's "arrived but not loaded"
  (`apps/api/routers/sla.py`) and the SLA check's late test (`core/steps/sla_check.py`, 7.31).
- `source_fetches` is append-only; a load points at its fetch (`loads.fetch_id`). No trigger reads a fetch's columns beyond its
  existence and outcome.

## 2. Assumptions (none changes the scope)

1. **Tokens** are exactly `{yyyy}` (4 digits), `{MM}` (2 digits) and `{dd}` (2 digits), case-sensitive (`{mm}` is unknown).
   Any other `{...}`, and a lone `{` or `}`, is `unknown_token`. Every other character is literal.
2. **"No date token"** means the pattern lacks any of the three: the as-of date must be a whole date, so all three are needed
   (`no_date_token`, the message names the missing ones). A token used twice is `token_twice`.
3. The whole file name must match (anchored), case-insensitively, the extension included. An impossible date (2026-02-30) is
   not a match.
4. **A file Amaze stored itself** (an upload or re-upload: `<UTC stamp>_<safe name>`) is matched on the part after the stamp,
   with each literal character the safe name would have replaced allowed to be `_`. So "BBG security master {dd}-{MM}-{yyyy}.csv"
   takes both a dropped `BBG security master 02-12-2026.csv` and a re-uploaded `20261206T…Z_BBG_security_master_02-12-2026.csv`.
5. **Which file**: the matching file with the latest date in its name; then the latest modification time; then the name that
   sorts last. Without a pattern nothing changes.
6. `stored()` with a pattern counts only matching files, and its "newest" is the modification time of the file `fetch()` would
   take, so the "!" and the SLA check never say a file waits that a fetch would not take.
7. **No pattern** is a version too: a person may clear the pattern (a new version with no pattern), which brings back today's
   behaviour. The first version cannot be "no pattern" (nothing to clear: `pattern_unchanged`, nothing written); saving the
   pattern in force is `pattern_unchanged` too.
8. Only a feed whose connector is `dropzone` has a pattern (the step: `not_a_drop_folder`, 422; the database checks it too).
   Length 1 to 200 after trimming. A `/` or `\` is refused as `path_in_pattern` (a file name has no folder): not in the brief,
   but such a pattern could never match, so a person is told why instead of seeing nothing taken.
9. **Where the as-of date lives**: the new nullable column `source_fetches.as_of_date` (`date`), written by `record_fetch()` for a
   fetched file taken by a pattern; a check allows it only on a `fetched` row. No load trigger changes: the feed page's Loads
   read it through `loads.fetch_id`. A go-live test load has no fetch: no as-of date.
10. A file that matches but cannot be read as a table (7.29) is fetched as today (not-a-table folder) and carries its as-of
    date; step 12 holds it as today.
11. **Not matching** lists the candidate files (hidden, `*.tmp`, `*.part` excluded, as for a fetch) whose names do not match,
    sorted by name, returned by `GET /file-pattern` (the folder listed with no database connection held). With no pattern the
    list is empty. Shown only when non-empty.
12. Rights: every backend role reads; `backend_team` sets (as 7.32a). Feed row locked first, then the version is read.
13. `amaze_delete_feed()` gets a new version that deletes the feed's `feed_file_patterns` rows (as 0049 did for its tables).
14. Follow-up (not done here): using the as-of date as the business date for SLAs and 7.32a dependencies.

## 3. Storage (migration 0052)

- `feed_file_patterns` (append-only): `id`, `created_at`, `feed_id` (FK feeds), `version` (unique per feed, >= 1), `pattern`
  (text, NULL = no pattern; when set, `length(btrim(pattern))` 1..200), `decided_by` (non-blank). Guard
  `amaze_guard_feed_file_pattern()`: version = previous + 1; the feed's connector is `dropzone`.
- `source_fetches.as_of_date date NULL`, check `as_of_date IS NULL OR outcome = 'fetched'`.
- `amaze_delete_feed()` new version: also deletes `feed_file_patterns` of the feed.
- Downgrade stops, naming 0052, while a `feed_file_patterns` row or a fetch with an as-of date exists.

## 4. Tasks

### T1 The pattern, a person's setting
- `ports/connectors/file_pattern.py`: `parse_pattern()` (raises `PatternRefused` with the outcome), `match()` (the date or None).
- `core/steps/file_pattern.py`: `set_file_pattern()` (`file_pattern_saved`, `pattern_unchanged`; refused 422: `no_date_token`,
  `token_twice`, `unknown_token`, `path_in_pattern`, `not_a_drop_folder`), `file_pattern_of()` (`file_pattern_shown`).
- `apps/api/routers/file_pattern.py`: `GET/POST /api/amaze/feeds/{id}/file-pattern`.
- Tests: valid patterns saved as versions; each refusal; the database refuses a skipped version and a non-dropzone feed; an
  impossible date never matches.

### T2 Taking the right file
- `DropzoneConnector.fetch(ref, pattern=None)` and `stored(ref, pattern=None)`; `FetchedFile.as_of_date`.
- `fetch_plan()` reads the pattern in force; `fetch_file()` passes it; `record_fetch()` writes `as_of_date`.
- `stored_file_check()` carries the pattern.
- `LoadOnPage.as_of_date`; the Loads table shows "As of <date>" under When.
- Tests: two dated files, the later date taken though older on disk; a non-matching newer file ignored; no matching file is
  `source_down`; the as-of date stored and shown; the SLA arrived check ignores a non-matching file.

### T3 People see what was ignored
- `GET /file-pattern` answers `not_matching`; the Schedule section's "File name" panel shows "Not matching the pattern: <names>".
- Tests: pytest for the list; vitest for the line.

## 5. Out of scope
Patterns for HTTP sources; the as-of date as the business date for SLAs or dependencies (follow-up); renaming or moving files.

## 6. Done when
`pytest -q -n 6`, the backend UI suite, the PoC story (`REQUIRE_FOUR_EYES=true`), the operator story and the demo story pass;
`tests/test_demo_data_scores.py` passes unchanged. One commit. Do not merge or push. Run `alembic upgrade head` on dev and on
Replit (migration 0052).
