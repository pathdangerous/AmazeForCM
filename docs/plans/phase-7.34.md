# Phase 7.34 — JSON and text downloads; a saved query as an API

Branch `phase-7.34` from `main` `2613941`. **No model call.** Migration `0051`. Owner feedback (Bhupen): "Option to create a
JSON file, text file, or API." A consumer can download in more formats, and can turn a saved query into an API another
system calls.

## 1. What exists today (read from the code)

- `apps/api/routers/consumer_queries.py` (7.27): `GET /api/consumer/products/{code}/download.{csv,xlsx}` (the whole table) and
  `GET /api/consumer/query/runs/{run_id}/download.{csv,xlsx}` (a view's result). Both go through `_file()`: a writer per
  format, the file written inside the request by `deliver_whole()` / `deliver_run()` (`core/steps/query_run.py`), which ask
  `product_context()` (entitlement) every time, compile with `core/engine/query_compile.py`, refuse over `QUERY_MAX_ROWS`
  (`too_many_rows`, 413) and record one `query_runs` row (kind `csv` or `xlsx`) only when the file was written whole.
- The audit (`core/steps/audit.py`) lists one row per `query_runs` row of kind `csv`/`xlsx`; the reports' usage block
  (`core/steps/reports.py`) counts them as downloads.
- Saved queries (`core/steps/saved_queries.py`, migration 0045): `saved_queries`, `saved_query_versions`,
  `saved_query_events` (append-only), the view `saved_query_current`; `run_saved()` runs the latest version on the latest
  release; a removed column is `columns_removed` until the user sends `drop`; an archived one raises `SavedQueryArchived`.
- `query_runs.kind` is checked `IN ('view', 'csv', 'xlsx')`; it has no foreign key.

## 2. Assumptions (none changes the scope)

1. **JSON keys** are the column labels, exactly the CSV header, so a JSON object and a CSV row line up one to one.
2. **JSON types**: `integer` and `decimal` are JSON numbers (a decimal is written with its exact digits, never through a
   float), `boolean` is `true`/`false`, `string`, `date` and `datetime` are strings (ISO for the two dates; JSON has no date
   type), a missing value is `null`. A stored value that does not parse as its type stays as it is (the Excel rule).
3. **Text**: UTF-8, one header row of labels, tab-separated, `\n` line ends. Inside a value a backslash, tab, newline and
   carriage return are written `\\`, `\t`, `\n`, `\r` (PostgreSQL's text COPY escapes); null is an empty field, as in the
   CSV. Media type `text/plain; charset=utf-8`, file `<code>.txt` / `<code>-query.txt`.
4. JSON and text are new `query_runs` kinds (`json`, `txt`): the audit lists every kind but `view`, and the reports count
   every kind but `view` as a download. A refused download writes nothing, as today.
5. **Path**: the API is under its own prefix `/api/market/v1`, as asked; the key's management stays under `/api/consumer`.
6. **Key**: `secrets.token_urlsafe(32)` (32 random bytes, 43 URL-safe characters). Only `sha256(key)` hex is stored. A call
   hashes the presented key, finds the row by the hash (unique index) and compares the two hashes with
   `hmac.compare_digest`. No prefix of the key is stored or shown.
7. **"Versioned like saved_queries"**: `api_keys` holds each key once (owner, saved query, label, hash), never changed;
   `api_key_events` holds its lifecycle (`created`, then at most one `revoked`); the view `api_key_current` derives the state.
   Nothing is updated; a label is set once (renaming is not asked for).
8. **Label**: 1 to 80 characters, given by the owner (the UI prefills "API key").
9. **Last used** is the newest `query_runs.created_at` of the key: no column is updated on a call.
10. Who: any signed-in user who owns the saved query (saved queries are open to every user today). Only the owner lists or
    revokes a key; another person's saved query or key is 404, as for saved queries. No key on an archived saved query (409,
    and the database refuses it).
11. **The API call** is the in-app run of the saved query (latest version, latest release, the key's user, entitlement asked
    now, `columns_removed`) but delivers every matching row in the chosen format (`json` default), like a download, under
    `QUERY_MAX_ROWS`. There is no `drop` on the API: a removed column is 409 `columns_removed` until the owner saves an edit.
12. The key's user is found through `Identity.get_user(owner_id)`; a user who no longer exists is `key_invalid` (401).
13. Answers: unknown or revoked key, no header, or a user gone: 401 `{"outcome": "key_invalid"}` (one body for all);
    another saved query's key: 403 `not_your_query`; an archived saved query: 409 `query_archived`; `not_entitled` 403,
    `product_not_found` / `no_released_data` 404, `too_many_rows` 413, `timed_out` 408, `columns_removed` 409, `nothing_left`
    422 (as in-app).
14. **Audit**: one `query_runs` row per answered call, with the new column `api_key_id` (no foreign key, like the rest of
    the table), the user, the saved query and version; the audit summary names the key by id. A refused call writes nothing
    (as every refused run today).
15. The key appears only in the one create response body. It is not in a log, an audit row, an error, a stored payload or
    a URL (it is sent in a header, never a query parameter). The request header is never logged by the app.
16. Revoking a revoked key is 409 `already_revoked` (the unique index refuses it too).

## 3. Storage (migration 0051)

- `api_keys` (append-only): `id`, `created_at`, `owner_id`, `saved_query_id` (FK `saved_queries`), `label` (1–80),
  `key_hash` (64 hex, unique). Guard `amaze_guard_api_key()`: the owner is the saved query's owner, and the saved query is
  not archived.
- `api_key_events` (append-only): `id`, `created_at`, `api_key_id` (FK), `event` (`created`, `revoked`), `by`. Unique
  `(api_key_id, event)`. Guard `amaze_guard_api_key_event()`: `by` is the key's owner; `revoked` needs `created`.
- View `api_key_current`: the key's fields (no hash needed by the list), `revoked`, `revoked_at`.
- `query_runs`: `ck_query_runs_kind` gets a new version (`view`, `csv`, `xlsx`, `json`, `txt`); new column `api_key_id uuid`
  and check `api_key`: `api_key_id IS NULL OR (saved_query_id IS NOT NULL AND kind IN ('json', 'csv', 'txt'))`.
- Downgrade stops, naming 0051, while an `api_keys` row or a `query_runs` row of kind `json`/`txt` or with an `api_key_id`
  exists.

## 4. API

- T1: `GET /api/consumer/products/{code}/download.json|download.txt`, `GET /api/consumer/query/runs/{id}/download.json|download.txt`.
- T2: `GET /api/consumer/saved-queries/{id}/api-keys` (`api_keys_listed`), `POST` the same (`{label}` → `api_key_created`
  with `key`, the one time it is sent), `POST /api/consumer/api-keys/{key_id}/revoke` (`api_key_revoked`);
  `GET /api/market/v1/saved-queries/{id}/data?format=json|csv|txt`, header `X-Api-Key`.
- Steps: `core/steps/query_run.py` (kinds `json`, `txt`; `api_key_id` on a delivery), `core/steps/api_keys.py` (create,
  list, revoke, `resolve_key()`, `deliver_saved()`), repository `core/repositories/api_keys.py` (raw SQL, like saved queries).

## 5. Screens (consumer-ui)

- Get this data → Whole table and the Result: "Download JSON" and "Download text" beside CSV and Excel.
- My saved queries: an "API" action per row opens a panel: label, "Create API key"; the new key shown once in a box with a
  Copy button and "This key is shown once"; the list (label, created, last used, Active/Revoked) and Revoke per active key;
  the call to make (`GET /api/market/v1/saved-queries/<id>/data?format=json`, header `X-Api-Key`).

## 6. Tasks (tests first; RED then GREEN pasted in the report)

- **T1** JSON and text downloads. Tests: same rows as the CSV for the same run and for the whole table; JSON types; a tab,
  newline, CR and backslash escaped in text; `not_entitled`; `too_many_rows`; one audit row each. vitest: the two buttons in
  Get this data and in the Result.
- **T2** Save as API. Tests: migration 0051 up/down/refusal; the guards; create shows the key once and stores only its
  hash; the endpoint returns the same rows as the in-app run (json, csv, txt); revoked, unknown, missing and other-query
  keys refused; the user losing entitlement refused on the next call; an archived saved query refused; the key's text in
  no table and no log record; two keys per query independent; commit visibility (create, revoke, a call, a JSON download).
  vitest: create (shown once), list, revoke.

## 7. Out of scope

Rate limits, expiry dates, OAuth, keys for anything other than a saved query, the backend app.

## 8. Outcome and deviations

- T1 and T2 built as planned; the run outcomes and test lines are in the phase report.
- Deviation: `tests/test_migrations.py` lists the new nullable check `ck_query_runs_api_key` as reviewed (its NULL cases are in
  `tests/test_db_api_keys.py`); `core/steps/reports.py` counts json and txt as downloads (assumption 4).
- Deviation: `saved_queries.run_saved()` now calls the new `runnable()`, shared with the API, so both refuse alike (no
  behaviour change; the 7.27 saved-query tests pass unchanged).
- `consumer_queries._file()` became the public `file_response()`, used by the market router; the four download routes per
  place are registered in a loop.
