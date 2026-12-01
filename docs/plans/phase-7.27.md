# Phase 7.27 — Get this data: the whole table, or a part of it

Owner feedback: the consumer page that opens on a data preview is not liked. The user should get **the whole table**, or **ask for
a part of it** and have a query built for them, and keep both the result and a saved query. Status: **T0 design, for review.
Nothing below is built until the owner approves it.** Migration `0045` is the only one.

Rules held: **AI proposes; people decide; rules execute.** The agent returns a structured `QuerySpec` and nothing else; the person
confirms or edits it; only SQL that code compiles from that structure runs (rule 2: no model output is executed, and the model's
schema has no SQL in it). Entitlement stays `core/entitlement` (rules, no model). Only released data is queried. Every run is
recorded. No guard is loosened; every negative outcome is a typed result (rule 3).

## 1. What exists today (read from the code, not assumed)

- `apps/consumer-ui/src/views/ProductView.tsx` loads the page (`GET /api/consumer/products/{code}`), then, if entitled,
  `GET .../preview` (the first 100 rows, `core/steps/product_page.preview()`, `PREVIEW_ROWS`) into a `DataGrid`, with Excel and CSV
  buttons in the hero. That preview section is the thing the owner dislikes. The dictionary, trust donut, lineage, "left out"
  notes and the Access restricted alert are on the same page.
- Rows are `standard_records.values` (JSONB, element key to value; decimals and dates are stored as strings, booleans as JSON
  booleans) of the product's feed's **latest released load** (`LoadRepository.latest_released(feed_id)`); `StandardRecordRepository`
  has `iter_for_load()` (by `row_number`). Column order is `product_page._columns()` (the source file's order, only elements the
  feed's current mappings name); a column's label is the `rename` label of that load's standard stage, else the element's name.
  Both come from code that already exists and is reused unchanged.
- Entitlement: `product_page._access()` calls `decide()` on the product's grant events. Every product is **listed** to everyone;
  rows go to the entitled. `route_to_access()` gives the "Ask <owner> for access to <product>" text.
- Downloads: `GET .../download.csv|xlsx` in `apps/api/routers/consumer.py` (`export_rows()`, `_typed()`, `_bold()`, spooled temp file).
- Agents: `DiscoveryAssistant` is read only (`approver_roles ()`); `IntentAgent` is A2 with `approver_roles ("requester",)` and a
  `scope` proposal that only the requirement's requester decides (`decide_scope()`). `proposals.kind` is a CHECK (`ck_proposals_kind`,
  last made by 0038). `Agent.__init__`'s prompt is `render_input()`: **the whole input model is sent to the model as JSON.**
- `tests/test_azure_strict_schemas.py` walks every agent's output schema against Azure strict rules: every object lists every
  property in `required`, `additionalProperties` false, **no** `minLength/maxLength/minItems/maxItems/minimum/maximum/pattern/default`,
  no free-form dict, at most 5 object levels. `tests/live/test_live_azure.py` has `MAX_CALLS = 13` (one case per agent).
- Reports and the audit (7.15): `core/steps/reports.py` builds numbers per owner/steward; `core/steps/audit.py` lists decisions,
  reruns, erasures, uploads, schedules and defects by month (UTC). Neither knows about consumption yet.
- The demo's security master (`Synthetic_Security_Master.xlsx`, 70 rows): `SECTOR` has 13 values (Technology 15 rows), `BEST_PE_RATIO`
  has 70 values (42 above 20), **`COUNTRY` is `ALL` in every row and `REGION` is `ALL` in every row**, and the glossary seed has no
  sector, P/E or country element (the demo story's glossary requests make them). See Q1.

## 2. Assumptions (numbered; correct me now or I proceed with these)

1. **Where it runs:** in the application's PostgreSQL, as one `SELECT` over `standard_records` of the product's latest released
   load, in a `READ ONLY` transaction with `SET LOCAL statement_timeout`. Not DuckDB (it would copy the rows into memory a second
   time) and not the rule sandbox (that is for agent-proposed rule SQL, and stays the only place that runs it). Nothing newer
   than PostgreSQL 14 is used (`->`, `->>`, `strpos`, `starts_with`, `= ANY(array)`).
2. **No SQL text from outside code.** The compiler's SQL is assembled from fixed fragments chosen by the operator and the data type
   (a closed table in code). Every column key, value and number reaches PostgreSQL as a **bind parameter**, including the column key
   in `"values" -> CAST(:k AS text)`. The runner also refuses any statement that does not start with `SELECT` or that has a `;`
   (a belt-and-braces check; tested with hostile values).
3. **A "run" is one execution against one released load.** The run row pins `load_id` and the spec, so paging and downloads of
   that run read the same load even if a new load is released meanwhile. A saved query's "Run on latest data" is a new run. A
   run is never replayed against a newer load.
4. **Result columns are in the product's column order**, not the chip order (assumption in the owner's text: "in the product's
   column order"). Selecting columns is choosing a subset. The whole-table result is therefore byte-identical to today's download.
5. **Filters are ANDed**; there is no OR and no nesting (out of scope). At most 10 filters, 3 sort keys, 50 values in `in`,
   200 characters per text value. Limits are enforced by the compiler (typed `bad_spec`), **not** in the model's schema (strict mode
   refuses `maxItems`).
6. **Comparison never matches a missing value.** `=`, `!=`, `<`, ... on a row whose value is missing are false (SQL `NULL` rule);
   use `is_null` / `not_null`. The UI says so next to the operator.
7. **Text is compared case-insensitively** for `=`, `!=`, `in`, `contains`, `starts_with` (both sides `lower()`); `contains` is
   `strpos(lower(x), lower(v)) > 0` and `starts_with` is `starts_with(lower(x), lower(v))`, so there is no LIKE escaping to get wrong.
   Sorting text uses the database's default collation.
8. **Limits from settings** (new, with `.env.example`): `QUERY_TIMEOUT_SECONDS` (default 20), `QUERY_MAX_ROWS` (default 200000: the
   most rows one download or one run may deliver), `QUERY_PAGE_MAX` (default 200; the page size is 50 unless asked). A page is
   always allowed; a **download** of more than `QUERY_MAX_ROWS` matches is `too_many_rows` (nothing is written, the user is told the
   count and to narrow the query).
9. **The agent's privacy boundary.** `render_input()` sends the whole input to the model, so the input holds the request text, the
   product's code, name and description, and each column's key, label, definition, type, unit and **at most 20 distinct values of
   a text column that has at most 20 distinct values, each at most 40 characters** (a sector list, never an id). **The asker's id
   is not in the model's input**: `asked_by` is a `Field(exclude=True)` on the input model (`model_dump()` leaves it out of the
   prompt and the stored input; `to_proposals()` still reads it). A test checks the rendered prompt does not contain it. Distinct
   values are data, so they are read and sent **only after the entitlement check passes**.
10. **The proposal.** A new proposal kind **`query_spec`** (migration 0045: `ck_proposals_kind` gets a new version, the old
    values stay valid): `feed_id` and `requirement_id` null, `approver_roles ("requester",)`, payload
    `{product_code, asked_by, request, spec, notes}`, one new CHECK (`product_code` and `asked_by` are non-blank strings). Only
    `asked_by` may decide it (typed `not_your_query`, code only, like `decide_scope()`); Run approves it, Start over rejects it. If the
    final spec differs from the proposed one, the approval note is `edited` and the run row says `edited = true` and keeps both
    spec hashes. No other guard is touched. The first RED test of T2 confirms the `approvals` guards accept a `requester` step on a
    feed-less proposal; if one does not, the fix is a new guard version, never a work-around (see Q2 for the alternative).
11. **Saved queries are the user's own configuration**, versioned and append-only. Tables, with **no foreign keys** to products,
    feeds or loads (the 7.23 and 7.25 pattern: usage and a user's own queries outlive a deleted feed; `amaze_delete_feed()` is
    untouched, a test proves it). A product that is gone is the typed `product_gone`.
12. **Archive is one way** (recorded in `saved_query_events`; no restore in this phase, see Q3). Archived queries are hidden from
    My saved queries and still readable by the audit and by `query_runs`.
13. **A column that left the product** (a mapping changed; `_columns()` no longer names the element): a saved query that uses it
    answers `columns_removed` with the names and **runs nothing**. The user presses *Run without them*, which re-sends the run with
    `drop = [names]`; the run executes the spec **with those columns and any filter or sort on them removed**, and says so in the
    result ("Ran without: P/E ratio (also in a filter, so more rows may match)"). The saved version is not changed; **Edit** makes a
    new version. If no column is left: `nothing_left`.
14. **Entitlement is checked on every call that returns rows or the dictionary's values**, never remembered from an earlier
    call (section 7). A run id or a saved-query id of someone else is `404` (its existence is hidden), as `_own_requirement()` does.
15. **The preview is removed**: `GET /products/{code}/preview`, `product_page.preview()`, `PREVIEW_ROWS`, the UI's `ProductPreview`
    and the "Preview" section and their tests. The old download URLs stay and become the whole-table run (one code path), so the
    HTTP body for "nothing released" changes from `no_data` to **`no_released_data`** (the owner's name), in the API, the UI's
    refusal kind and their tests. Lineage, the trust donut and the "left out / waiting for glossary" notes stay as they are.
16. **UTC everywhere in this phase**: freshness reads `Updated daily, last released 2026-12-01 07:12 UTC`, and the as-of line of a
    result uses the same helper. The existing `formatWhen()` in `theme.ts` prints the **browser's local** time (`getHours()`), so
    it is not used for these lines; the new `formatUtc()` lives in `apps/consumer-ui/src/format.ts`, because `theme.ts` is
    byte-identical in both apps and is not touched. `created_at` on every new row is the database clock
    (`_created_at(clock=True)`); no `date.today()` and no machine-local day anywhere; the day and month boundaries of `query_runs`
    in reports and the audit are UTC.
17. **Migration `0045` is built across T2 to T4** (the proposal kind in T2, `query_runs` in T3, the saved-query tables in T4) as one
    file, because nothing is applied to dev or Replit until the phase is pushed. Its downgrade is tested at the end of T4.
    Alembic is run by you at the end (the closing message says when).
18. The mock provider is deterministic and rule based. It reads only the dictionary in its input (column keys, labels,
    definitions, hint values), never the database and never a fixture of its own, so it works for any product.

## 3. QuerySpec (core/domain/query.py)

Strict-mode compatible (it is also the agent's output): every property required, nullable fields are `anyOf [x, null]`, enums are
`Literal`, no bounds, no dict, depth 3.

```python
Operator = Literal["=", "!=", "<", "<=", ">", ">=", "between", "in", "contains", "starts_with", "is_null", "not_null"]

class Filter(BaseModel):      # extra="forbid"
    column: str               # an element key of the product
    op: Operator
    value: str | None         # the one value, as text; cast to the column's type by the compiler
    value2: str | None        # the upper end of `between` (value is the lower end), else null
    values: list[str]         # for `in`, else []

class SortKey(BaseModel):
    column: str
    direction: Literal["asc", "desc"]

class QuerySpec(BaseModel):
    columns: list[str]        # element keys; at least one; shown in the product's order
    filters: list[Filter]     # ANDed
    sort: list[SortKey]       # then row_number ascending

class QueryBuilderOutput(BaseModel):
    spec: QuerySpec
    notes: list[str]          # what the agent could not map ("Not applied: 'in the US' ..."), shown above the chips
```

A value is always text on the wire; the compiler casts it (a number is `"20"`, a date `"2026-01-31"`). One shape for the model, the
API, the stored proposal and the saved version. The **spec hash** is SHA-256 of the canonical JSON of the spec after
normalisation (columns in product order, nothing else reordered).

### 3.1 Operators per data type (the closed table in `core/engine/query_compile.py`)

| Data type | Operators | Value cast (anything else is `bad_value`) |
|---|---|---|
| `string` | `=` `!=` `in` `contains` `starts_with` `is_null` `not_null` | text, trimmed, 1 to 200 characters |
| `integer` | `=` `!=` `<` `<=` `>` `>=` `between` `in` `is_null` `not_null` | `int()` of the text; `20.5` is refused |
| `decimal` | the same as integer | `Decimal()` of the text; NaN and Infinity refused |
| `date` | the same as integer | `date.fromisoformat()` (`YYYY-MM-DD`) |
| `datetime` | the same as integer | `datetime.fromisoformat()`; a date alone is read as that day 00:00 UTC |
| `boolean` | `=` `!=` `is_null` `not_null` | `true` or `false`, any case |

`between` is inclusive on both ends and needs `value <= value2`. `in` needs 1 to 50 values. `is_null` and `not_null` take no value
(a value given is `bad_spec`; a required value that is missing or does not cast is `bad_value`). Anything else for the type is `bad_operator_for_type` (it names the column, the type and the
operators it does allow).

## 4. The compiler and the run (T1, T3)

**`core/engine/query_compile.py`** (pure: no session, no clock, no model; the no-AI-import test already covers `core/engine/`):
`compile_query(spec, columns: Sequence[QueryColumn], *, load_id) -> Compiled | QueryRefusal`.
`QueryColumn = (key, label, data_type)` in the product's order. It returns the SELECT, the COUNT, the bind parameters, the labels
and types in output order, and the spec hash.

```sql
SELECT "values" -> CAST(:c0 AS text) AS c0, "values" -> CAST(:c1 AS text) AS c1
FROM standard_records
WHERE load_id = :load_id
  AND (CAST("values" ->> CAST(:f0 AS text) AS numeric) > CAST(:v0 AS numeric))
  AND (lower("values" ->> CAST(:f1 AS text)) = lower(CAST(:v1 AS text)))
ORDER BY CAST("values" ->> CAST(:s0 AS text) AS numeric) DESC NULLS LAST, row_number
LIMIT :limit OFFSET :offset
```

(`->` keeps the stored JSON types so the page shows what the downloads show.) The runner adds `SET TRANSACTION READ ONLY` and
`SET LOCAL statement_timeout`. Typed refusals, all `StepResult`s with an `outcome`, in `core/domain/query.py`:

| Outcome | Raised by | Carries |
|---|---|---|
| `unknown_column` | compiler | the key, and `filter_index` or `sort_index` or `column_index` where it was used |
| `bad_operator_for_type` | compiler | column, type, operator, allowed operators |
| `bad_value` | compiler | column, `filter_index`, the text given, why ("not a number", "not a date") |
| `bad_spec` | compiler | empty columns, duplicates, over a limit, `between` out of order, a value on `is_null` |
| `product_not_found` | step | the code |
| `not_entitled` | step | the route to access |
| `no_released_data` | step | (the product has no feed, or no released load) |
| `too_many_rows` | step (download only) | matches, the limit |
| `timed_out` | step | the limit in seconds (PostgreSQL's `statement_timeout`; the transaction is rolled back, nothing recorded as a run) |

`core/steps/query_run.py` (no model call; reads, then one `query_runs` write): `run_query()` = find the product, `decide()`,
latest released load, columns and labels (the existing `_columns()`, `_labels()`), compile, count, first page, record the run.
`deliver_rows()` = the same compile for a download, streaming with `yield_per(1000)`, bounded by `QUERY_MAX_ROWS`. The existing
`/download.csv|xlsx` URLs call it with the whole-table spec. `iter_for_load()` stays for the engine and the rules (not touched).

## 5. API (apps/api/routers/consumer.py and a new `consumer_queries.py`; all under `/api/consumer`)

| Method and path | Who | Does | Returns |
|---|---|---|---|
| `GET /products/{code}/query/form` | any user, entitled | the dictionary for the builder: per column key, label, definition, type, allowed operators, hint values | `QueryForm` or a refusal |
| `POST /products/{code}/query/propose` `{request}` | `requester` | entitlement, then the agent (read, end the transaction, call, lock and check, write: the repo pattern); writes the call row and a `query_spec` proposal | `{proposal_id, spec, notes}`; 503 `external_agent_unavailable` if the model is down (writes nothing) |
| `POST /products/{code}/query/proposals/{id}/reject` | the asker | "Start over": rejects the pending proposal | `{outcome: "rejected"}` |
| `POST /products/{code}/query/runs` `{spec, proposal_id?, saved_query?: {id, drop?}}` | entitled | validates and compiles the **spec in the body** (never the proposal's), approves the proposal (note `edited` if it differs), runs, records | `{run_id, as_of: {load_id, released_at}, rows_matched, dropped, page: {columns, rows, offset, limit}}` or a refusal |
| `GET /query/runs/{run_id}/page?offset=&limit=` | the run's owner, entitled | the next page of the pinned load | the page |
| `GET /query/runs/{run_id}/download.csv` and `.xlsx` | the run's owner, entitled | a new `query_runs` row (kind `csv` or `xlsx`), streamed | the file (`Content-Disposition`) |
| `GET /products/{code}/download.csv` and `.xlsx` | entitled | the whole-table run, same code | the file (as today) |
| `GET /saved-queries` | the user | not archived, newest first: name, product, version, summary, last run, `status` (`ok`, `columns_removed`, `product_gone`, `not_entitled`) | list |
| `POST /saved-queries` `{product_code, name, spec, run_id?}` | entitled | saved query + version 1 | `SavedQuery` |
| `POST /saved-queries/{id}/versions` `{name, spec}` | owner | Edit: version n+1 | `SavedQuery` |
| `POST /saved-queries/{id}/archive` | owner | an `archived` event | `{outcome: "archived"}` |
| `POST /saved-queries/{id}/run` `{drop?}` | owner, entitled | the latest version on the latest release (`columns_removed` first, if any) | as `runs` |

HTTP: refusals of the compiler are `422 {detail: {outcome, ...}}`; `not_entitled` is `403` with the route; `product_not_found`,
`no_released_data`, `product_gone` and an unknown or foreign run or saved query are `404`; `too_many_rows` and `timed_out` are `413`
and `408`; `columns_removed` is `409` with the names; a name or hand-edit conflict is `409` (`transactions.py`). Every body is
validated (`extra="forbid"`, request ≤ 500 characters, name 1 to 80). Pagination: the page endpoint, `limit` ≤ `QUERY_PAGE_MAX`.

## 6. Storage (migration 0045)

All tables are append-only (the existing refuse-UPDATE/DELETE/TRUNCATE guard functions), with the database clock for `created_at`.

- `proposals`: `ck_proposals_kind` + `'query_spec'`; `ck_proposals_names_a_query` (for that kind, `payload ->> 'product_code'` and
  `'asked_by'` are non-blank strings and `feed_id` and `requirement_id` are null).
- `query_runs`: `id, created_at, user_id, product_id, product_code, load_id, kind` (`view`, `csv`, `xlsx`), `spec jsonb, spec_hash,
  proposed_spec_hash` (null for a whole-table or hand-built run), `proposal_id` (null), `saved_query_id` and `saved_query_version`
  (null), `dropped text[]`, `edited boolean, rows_matched, rows_returned, ms`. Checks: `kind`, `rows >= 0`, `ms >= 0`, hashes are 64
  hex, `(saved_query_id IS NULL) = (saved_query_version IS NULL)`. A refused or timed-out run is **not** a run (nothing was
  delivered); paging a view's later pages is not recorded (the first page is the run).
- `saved_queries`: `id, created_at, owner_id, product_id, product_code`.
- `saved_query_versions`: `id, created_at, saved_query_id, version, name, spec jsonb, spec_hash, request text null, proposal_id null,
  created_by`. Guard trigger: `version` is 1 or the previous version plus 1, `created_by` is the saved query's owner, the name is 1
  to 80 characters, the spec is a JSON object with `columns`, `filters` and `sort`. Unique (`saved_query_id`, `version`).
- `saved_query_events`: `id, created_at, saved_query_id, event` (`archived`), `by`. Guard: only the owner; at most one `archived`.
- A view `saved_query_current` (latest version, archived or not), like `defect_current`.

Lock order: advisory locks only, `lock_saved_query(id)` before the next version is read (the 7.25 pattern). A saved-query run takes
no lock (it writes only a `query_runs` row). `amaze_delete_feed()` and every earlier guard are unchanged.

## 7. Entitlement check points (all `decide()` through `product_page._access()`; no model, no new rule)

| Where | Check | If not entitled |
|---|---|---|
| `GET query/form` | before the dictionary's hint values are read | 403 `not_entitled` with the route |
| `POST query/propose` | before the hint values are read **and** again in `before_write` (a grant revoked during the call writes nothing) | 403, no model call |
| `POST query/runs` | before compile | 403 |
| `GET runs/{id}/page` and `/download.*` | on every call (a revoked grant stops a half-browsed result) | 403 |
| `GET products/{code}/download.*` | before the whole-table run | 403 |
| `POST saved-queries` and `.../versions` | before saving | 403 |
| `POST saved-queries/{id}/run` | before the run (the saved query itself stays readable: the list shows `not_entitled` and the route) | 403 |

`GET /products/{code}` (the page) stays visible to everyone, as today. The product page and the dictionary carry no row values.

## 8. The agent (T2)

`agents/query_builder.py`: `QueryBuilderAgent`, `prompt_id "query_builder"`, A2, `approver_roles ("requester",)`.
Input `QueryBuilderInput`: `request`, `product` (code, name, description), `columns` (key, label, definition, data_type, unit,
`values`), and `asked_by: str = Field(exclude=True)`. Output `QueryBuilderOutput` (section 3). `to_proposals()` makes one
`query_spec` proposal. Prompt `query_builder.v1.yaml`: choose only column keys from the input; only operators the type allows;
values as text; use a hint value exactly as written when the request names one; **never invent a column, value or filter: put what
you could not map in `notes`**; no SQL. Code then **normalises the output before it is shown** (keys that are not in the product
are dropped and noted, operators the type does not allow are dropped and noted): what reaches the person is always compilable
or says why not. Added to `agents/registry.py`, the strict-schema test's `AGENT_MODULES` and the live test (**`MAX_CALLS` 13 to 14**,
one case). Mock: deterministic, rule based over the input's dictionary only (assumption 18): column synonyms from key, label and
definition words ("P/E", "PE ratio", "price earnings" all find a column whose words match), comparison phrases (`above`, `over`,
`more than` give `>`; `below`, `under` give `<`; `at least`, `between X and Y`, `not`, `starts with`, `contains`), a word equal to a
hint value gives an `=` on that column ("technology" gives Sector = Technology), the words after a colon or "show" or "with" name
the columns. A phrase that matches nothing (here "in the US" when Country's values are only ALL) goes to `notes` and **never
becomes a filter**.

## 9. Screen-by-screen spec (consumer-ui; Mantine; `theme.ts` untouched and byte-identical in both apps; 4.5:1 pairs only)

House rules for every screen: native `<select>`, native checkboxes and radios, a disabled button carries `disabled`, warning and
info are **fills with the normal text colour**, never coloured text, one `<h1>` per page, no heading level skipped, every control has
a visible label, status changes are announced (`role="status"` / `role="alert"`), a 16 px side gutter at 320 px with no horizontal page
scroll (tables scroll inside their own container), the same loading skeleton, empty and error states as the other pages.
`data-testid`s are listed with each screen so the tests and the Playwright story can use them.

### S1. Product page `#/product/<code>` (replaces `ProductView`; no raw rows anywhere)

Top to bottom:

1. Breadcrumb `Catalogue / <Domain> / <Product>` (as today).
2. **Header card.** `<h1>` product name; chips: domain, visibility, and `You have access` / `Access restricted` (as today).
   **What this data is**: the product's description, a paragraph. A definition list: **Owner** (name); **Freshness**
   `Updated daily, last released 2026-12-01 07:12 UTC` (the schedule label from `update_frequency` plus the UTC release time;
   `One-time load, released ...`; `Not released yet`); **Size** `1,204 rows · 9 columns` (counts only); **Trust** (entitled only,
   as today): the donut and `97.1 trust score · 3 of 120 rows flagged`. A paused feed keeps its fill banner (`Paused: not updating
   since ...`).
3. **Get this data** (section S2) when entitled and released.
   Not entitled: the Access restricted panel in its place (info fill, the route text, `data-testid="product-route"`), and the
   dictionary below still shows (it is business metadata). Nothing released: `No data has been released for this product yet.`
   (`product-no-data`), no actions.
4. **What is in it**: the dictionary grid (Column, Definition, Type, Unit; the same `DataGrid`, titled `Columns and definitions`,
   `N columns`), then the existing lineage card and "left out / waiting for glossary" notes, unchanged.

States: loading skeleton; 404 `This product does not exist or was removed.` with the link back to the catalogue; any other error
shows the message and **Try again**. `data-testid`: `product-page`, `product-freshness`, `product-owner`, `product-trust`,
`product-dictionary`.

### S2. Get this data (a card on the product page, anchor `#get-data`)

`<h2>Get this data</h2>` and a native radio group (`<fieldset><legend>How much do you need?</legend>`):

- (•) **Whole table**: `All 1,204 rows and 9 columns of the release of 2026-12-01 07:12 UTC.` Buttons: **Show table** (opens S4 with the
  whole-table spec), **Download CSV**, **Download Excel**. While a download runs the buttons are disabled and a `role="status"` line
  says `Preparing the file...`. `too_many_rows`: an info-fill message `This table has 1,204,331 rows; a download is limited to
  200,000. Ask for a part instead.` with a button **Ask for a part** that switches the radio. `timed_out`: `The data took longer than
  20 seconds to prepare. Ask for a part instead.`
- ( ) **Ask for a part**: shows the query builder (S3) in place.

Default is **Whole table**. Choosing a radio never calls the server; the form call (`query/form`) happens when **Ask for a part** is
first chosen (`aria-busy` skeleton while it loads; a refusal replaces the builder with its message).
`data-testid`: `get-data`, `get-whole`, `get-part`, `whole-show`, `whole-csv`, `whole-xlsx`.

### S3. Query builder (inline in S2)

1. **Request** (`<label for>` `Describe the part you need`): a textarea, 500 characters with a counter (`123 / 500`), placeholder
   `For example: US technology stocks with P/E above 20: ticker, name, sector, P/E`. Buttons: **Build my query** (primary,
   `disabled` while empty or busy) and **Build it myself** (secondary: all columns, no filters, no model call). Busy:
   `Building your query...` (`role="status"`).
2. **Proposed query** (appears after Build; focus moves to its heading): `<h3>Proposed query</h3>` and the sentence `Proposed by the
   query assistant. Nothing runs until you press Show result.` **Notes** (if any) in an info-fill box: `Not applied: "in the US".
   Country only holds ALL.` A person who used *Build it myself* sees no proposal sentence.
3. **Three chip groups**, each a labelled group (`role="group"`, `aria-label`):
   - **Columns**: one chip per column, its label, with a remove button (`aria-label="Remove column Ticker"`; the last one cannot
     be removed: that button is `disabled` with `title="A query needs at least one column"`). **Add column**: a native select of the
     columns not yet chosen (`label (type)`), adding on change.
   - **Filters**: one chip per filter, `P/E ratio > 20`, `Sector = Technology`, `Price date between 2026-01-01 and 2026-03-31`,
     `Ticker is missing`. A chip is a button that opens the filter editor under the group. **Add filter** opens the same editor blank.
     The editor: a native select **Column**; a native select **Operator** (only the operators of the column's type, section 3.1; a
     one-line hint `A row with no value never matches a comparison; use "is missing".`); the value controls for that operator
     (none for is missing and has a value; one for most; two (**From**, **To**) for between; **Values** as `one per line` for in);
     the input type follows the data type (`number` for integer and decimal with `inputMode`, `date`, `text`; **boolean** is a native
     select `true` / `false`); a text column with hint values offers them in a `<datalist>`. Buttons **Apply**, **Cancel**,
     **Remove filter**. Changing the column resets operator and value. Apply with a missing or unparsable value stays open with the
     message beside the field.
   - **Sort**: chips `P/E ratio, high to low` (maximum 3), each with remove; **Add sort**: a native select for the column and one for
     `low to high` / `high to low`. Order is the order of the chips; ties fall back to the file's row order.
4. **Actions**: **Show result** (primary; `disabled` while busy or with no column), **Start over** (secondary: asks for
   confirmation only if the spec was edited; rejects the pending proposal, clears the chips and the result).
5. **Server refusals** show next to the thing that caused them: `bad_value` and `bad_operator_for_type` on the filter chip
   (`aria-invalid`, the message linked with `aria-describedby`, and an error summary at the top of the group, `role="alert"`);
   `unknown_column` removes nothing silently: `Column X is not in this product any more` on the chip; `bad_spec` at the group; model
   down (503): `The query assistant is not available. You can build the query yourself.` and focus goes to **Build it myself**.
   Editing any chip after a result marks the result `Out of date: press Show result` (a fill chip, not coloured text).

`data-testid`: `query-request`, `query-build`, `query-myself`, `query-proposal`, `query-notes`, `chips-columns`, `chips-filters`,
`chips-sort`, `filter-editor`, `query-show`, `query-reset`.

### S4. Result (below S3, or below S2 for the whole table)

`<h3>Result</h3>`. A `role="status"` line: **`12 rows match` of 70 in the table**, then the **as-of** line `As of the release of
2026-12-01 07:12 UTC (load 3f2a91c4)`; if the run dropped something (saved query, assumption 13), an info-fill line `Ran without: P/E
ratio (also used in a filter, so more rows may match).` The grid: a read-only `DataGrid`, headers are the labels the downloads use,
`caption` `Query result`, 50 rows per page, **server paging** (Previous, Next, `Rows 1 to 50 of 123`; both disabled at the ends; a page
change shows the skeleton in the table body only). Numbers right-aligned; a missing value is an empty cell.
Actions above the grid: **Download CSV**, **Download Excel** (the whole result, not the page; the same states as S2 for
`too_many_rows` and `timed_out`) and **Save query**.

- **Save query** opens an inline form under the actions: **Name** (required, 80 characters, `label`), **Save**, **Cancel**. After
  saving: `Saved as "US tech high P/E". It is in My saved queries.` with the link. A second Save of the same run is allowed and
  makes another saved query (names are not unique). In a result opened from a saved query the button reads **Save as new query**.
- **Empty result**: `No rows match. Try removing a filter.` (the chips above stay editable; the download buttons are disabled).
- **Errors**: `no_released_data`, `not_entitled` (with the route) and `timed_out` replace the grid with their message and **Try
  again** / the route; a page fetch that fails shows an inline retry and keeps the earlier page.

`data-testid`: `query-result`, `result-count`, `result-asof`, `result-dropped`, `result-grid`, `result-prev`, `result-next`,
`result-csv`, `result-xlsx`, `result-save`, `save-name`, `save-confirm`, `result-empty`.

### S5. My saved queries `#/saved` (a new item in the top navigation, `My saved queries`)

`<h1>My saved queries</h1>`. A table (a `DataGrid`, no filters, sorted by last change): **Name**, **Product** (link to its page),
**Asks for** (`5 columns · 2 filters · sorted by P/E ratio`), **Version** (`v2`), **Last run** (UTC, `Never` if none), **Actions**:

- **Run on latest data**: runs the latest version on the latest release and shows S4 under the table (`Result of "US tech high P/E",
  version 2`); no Save button, **Save as new query** instead. `status` handling:
  - `columns_removed`: a warning-fill panel `These columns are not in <product> any more: P/E ratio (also used in a filter). It can
    run without them, so more rows may match.` with **Run without them** and **Cancel**. Nothing runs until the person presses it.
  - `not_entitled`: the route text in an info fill; Run and Edit are `disabled`.
  - `product_gone`: `This product no longer exists.`; Run and Edit are `disabled`, Archive stays.
  - `no_released_data`: `No data has been released for this product yet.`
- **Edit**: opens the product page's builder (`#/product/<code>/edit/<saved id>`) with the chips of the latest version and a **Name**
  field; **Show result** works as in S3; **Save as version 3** (primary, after a result or not) writes version n+1 and returns to the list
  with `Saved version 3.`; **Cancel** returns without writing. An archived or foreign id is a 404 state.
- **Archive**: a modal `Archive "US tech high P/E"?` / `It disappears from this list. Its past runs stay in the audit.` with
  **Archive** and **Cancel**; focus returns to the row that is next. The list announces `Archived "US tech high P/E".`

Empty: `You have no saved queries yet. Open a product, choose Ask for a part and press Save query.` with a link to the catalogue.
Loading and error states as the other lists. `data-testid`: `saved-list`, `saved-row-<id>`, `saved-run`, `saved-edit`,
`saved-archive`, `saved-removed`, `saved-run-without`.

## 10. Guards and tests (the list the owner asked for, made concrete)

**Python** (each file's first new test is shown RED before its code; one commit per task, never with a failing test):

- `tests/test_query_compile.py` (T1): every operator on every type it allows, with the SQL text and the parameters; every refusal
  (`unknown_column` in columns, filter and sort; `bad_operator_for_type` for each type's disallowed operator; `bad_value` for each
  cast; `bad_spec` for each limit); hostile values (`'; DROP TABLE x; --`, `%`, `_`, a 10,000 character string) appear **only** in
  the parameters; the SQL starts with `SELECT` and has no `;`; the output columns are in the product's order whatever the chip order;
  the spec hash is stable under reordered columns; a decimal and a date are cast, a missing value is never matched by a comparison.
- `tests/test_query_run.py` (T3, real PostgreSQL): operators return the right rows of a seeded released load; **only released
  data**: a held load, a received load and a newer held load never appear, `no_released_data` for a product with no release;
  not-entitled user gets `not_entitled` and nothing is read (a counter on the repository proves no row fetch), entitled by open,
  owner, user grant and role grant, and a revoked grant stops a run, a page and a download; limits: `too_many_rows` (the setting
  set to 5) and `timed_out` (the executor's `statement_timeout` is the setting; the test sets it to 1 ms against a load large
  enough to exceed it, and a RED run first shows whether that is deterministic on this machine; if not, the test seeds a
  deliberately slow filter, never a `pg_sleep` in the compiler's SQL); the **whole-table CSV equals today's download** byte for byte (the golden file is produced in the test from
  `iter_for_load`, an independent path) and the XLSX has the same cells; paging pins the load (a load released between page 1 and
  page 2 changes nothing); a `query_runs` row per run (who, product, hash, rows, ms, as-of load) and none for a refusal, a page
  beyond the first, or a rolled-back run; commit-visibility: the run row is visible to a second connection after the request.
- `tests/test_agent_query_builder.py` (T2): the output validates; the mock is deterministic (same input, same output, twice);
  the worked request of the demo gives the expected spec and a note for the unmatched phrase; **never an invented column or
  value** (a request that names a column the product lacks gives a note, not a filter); unknown keys and disallowed operators in a
  provider's answer are dropped and noted before they are shown; the answer is **never executed raw** (a test provider that
  returns `{"op": "= 1 OR 1=1"}` is refused by the schema, and a spec whose `value` is SQL is a bound parameter); the rendered
  prompt does **not** contain `asked_by`; hints are only low-cardinality text, at most 20 values of at most 40 characters; the call
  is logged (agent, provider, model, prompt version, input reference, output, and later who approved); the proposal is `query_spec`
  with `approver_roles ("requester",)`; the strict-schema test passes with the agent added; the live test has the new case and
  `MAX_CALLS = 14`.
- `tests/test_api_consumer_query.py` (T2, T3): **confirm or edit before run**: propose runs nothing and writes no `query_runs`
  row; run with the proposal's spec approves it (no `edited`), run with a changed spec approves it with `edited`; Start over
  rejects it; a second person cannot decide it (`not_your_query`); a model that is down is 503 and writes nothing; every refusal's
  HTTP code and body; 404 for another user's run id.
- `tests/test_db_saved_queries.py` and `tests/test_api_saved_queries.py` (T4): append-only (UPDATE, DELETE and TRUNCATE refused on
  each table), version n+1 only, only the owner writes a version or an archive, one `archived` event at most; Edit makes a new
  version and the old one is still readable; Archive hides the query from the list and from Run; **Run gives the latest released
  data** (release a new load, the same saved query returns the new rows and a new as-of); the **column-removed path** (a mapping
  removed: `columns_removed` with the names, nothing run, nothing recorded; with `drop` it runs without them and says so; a filter
  on a removed column is dropped and said; no column left is `nothing_left`; the saved version is unchanged); `product_gone` after
  `amaze_delete_feed()`; downgrade of 0045 and upgrade again; `amaze_delete_feed()` leaves `query_runs` and saved queries.
- `tests/test_reports_usage.py` (T3): the daily and monthly owner report gets a `usage` block per owner (runs, downloads, distinct
  users, rows delivered, per product), counted from `query_runs` in code over UTC days and months (a run at 23:59:59 UTC and one at
  00:00:00 UTC land on different days); the narrative may not state a figure the block does not hold (the existing rule); the audit
  month lists each **download** (kind `query`, who, product, spec hash, rows, as-of) and each `query_spec` decision (it is an
  `approvals` row, so it appears through the existing decision query; a feed-less proposal must not break it), in the CSV too.
- `tests/test_no_orphan_preview.py` (T5): the preview endpoint, `preview()` and `PREVIEW_ROWS` are gone.
- Existing structure tests extended: no `agents` import in `core/engine/query_compile.py` or `core/steps/query_run.py`; no
  `.complete(` outside `agents/base.py`; the new tables are in the append-only test's list.
- Commit-visibility tests (the standing rule, memory: one per committing endpoint, happy path only): propose, run, download, save,
  version, archive, reject. **The closing report states the test time they add.**

**UI** (vitest, jsdom; `npm --prefix apps\consumer-ui test`, run from a path with an upper-case drive letter): one test file per
screen: S1 (no preview request is made; the freshness line is UTC; a restricted product shows the route and no Get this data; no
released data), S2 (default whole table; the radio switch; downloads call the whole-table URLs; `too_many_rows` and `timed_out`
messages), S3 (Build disabled when empty; the chips render from a proposal; add, edit and remove a column, a filter of each type,
a sort; operators offered per type; the last column cannot be removed; Show result sends the **edited** spec; refusals land on the
right chip; model-down message and Build it myself), S4 (count and as-of; paging asks the server for the next page; empty result;
Download CSV and Excel call the run's URLs; Save query), S5 (list, empty state, Run, columns-removed panel and Run without them,
Edit, Archive modal and announcement, product-gone and not-entitled rows). A contrast and byte-identical `theme.ts` test already
exist and keep running; the new CSS adds no pair outside `CONTRAST_PAIRS`.

**Playwright** (three stories, plus the screens run): the `poc_story` and `operator_story` change only where the preview was used;
the `demo_story` gains Riley's path (section 12).

## 11. Tasks (one commit each; the suite is green before every commit)

| Task | Files (touched) | Done when |
|---|---|---|
| T0 | `BUILD_PLAN.md`, this file | **You approve it.** (Committed now, docs only.) |
| T1 | `core/domain/query.py`, `core/engine/query_compile.py`, `ports/config.py`, `.env.example`, `tests/test_query_compile.py`, the no-AI-import test | the compiler tests pass; nothing else changes |
| T2 | `agents/query_builder.py`, `agents/prompts/query_builder.v1.yaml`, `agents/registry.py`, `core/domain/query.py`, `core/steps/query_propose.py`, `migrations/versions/0045_*.py` (proposal kind), `core/domain/proposal.py`, `core/repositories/tables.py`, `core/repositories/hints.py`, `apps/api/deps.py`, router, strict-schema and live tests | propose and reject work end to end; the agent tests pass |
| T3 | `core/steps/query_run.py`, `core/steps/product_page.py` (preview removed), `core/repositories/query_runs.py`, `0045` (+ `query_runs`), consumer router (runs, page, downloads, old URLs), `core/steps/reports.py`, `core/steps/audit.py`, tests | whole table equals today's download; runs, pages and downloads recorded; usage in reports and audit |
| T4 | `core/repositories/saved_queries.py`, `core/steps/saved_queries.py`, `0045` (+ saved tables, guards), router, tests | versions, archive, latest-data run and the column-removed path pass |
| T5 | `apps/consumer-ui/src/**` (S1 to S5, `format.ts`, `api.ts`, `App.tsx`, `fixtures.ts`), `docs/ui-polish.md` | per-screen tests pass, the old preview tests are gone |
| T6 | `e2e/**` (demo story, screens run), `docs/demo.md`, `CLAUDE.md`, `BUILD_PLAN.md`, `graphify update .` | `pytest -q -n 6` alone, both UI suites and the three stories pass; summary lines pasted |

Commands: `pytest -q -n 6` (alone, at the end); `npm --prefix apps\consumer-ui test`; `npm --prefix apps\backend-ui test`;
`cd e2e; npx playwright test` (and the operator and demo configs). Dev ports 8000, 5173 and 5174 were free at the start of T0; if
they are busy when T6 starts I stop and ask.

## 12. Demo story (T6; `docs/demo.md` and `e2e/tests/demo_story.spec.ts`)

Riley Requester (after `python -m e2e.demo_consumer syn_security_master`) opens the security master product. S1 shows no rows. In
**Get this data** she chooses **Ask for a part** and types `US technology stocks with P/E above 20: ticker, name, sector, P/E`.
**Build my query** proposes Columns (ticker, name, sector, P/E), Filters (Sector = Technology; P/E > 20) and a note (see Q1); she
edits **one chip** (the P/E value), presses **Show result**, reads `N rows match of 70` and the as-of, **Download CSV**, **Save
query** as `US tech high P/E`, opens **My saved queries** and presses **Run on latest data**. The story asserts the rows against the
fixture's own values and the CSV against the page's rows.

## 13. Out of scope (deferred, one line each)

OR and grouped filters (the chips would need nesting); aggregation and group by; relative dates ("last month"); joins across
products; un-archive and restore of an old version; sharing a saved query or scheduling it; a per-column mask for restricted
columns; remembering the last request text; a cost or row estimate before running; caching the hint values (they are read per
call, a `shortcut:` with the bound on columns scanned).

## 14. Owner review of T0: approved, with these decisions

- **Q1:** keep the fixture. The demo request becomes `Technology stocks with P/E above 20: ticker, name, sector, P/E` (the story and
  `docs/demo.md`), and the story **also shows once** that adding `in the US` gives a visible `could not map: in the US` note and
  no invented filter. A test proves it (T2: the agent's unit test, the API test, and a vitest for the note).
- **Q2:** keep the `query_spec` proposal approved by the requester.
- **Q3:** archive is final in this phase.
- Section 12 (the demo story) and the "Not applied" wording in S3 follow Q1: the note reads `Could not map: "in the US". Country only
  holds ALL.` in both the agent's note and the UI.

### Outcome (T1 to T6 built; every line below is a fact checked by a test or a run, or a deviation)
- **T1** `core/domain/query.py`, `core/engine/query_compile.py`, three settings. The import-boundary test already scans `core/engine` and
  `core/domain`, so it covers the compiler without a change. Every operator on every type it allows is proved on real PostgreSQL
  (a temporary table named `standard_records` for the transaction), every refusal, hostile values (only ever parameters), the hash.
- **T2** `QueryBuilderAgent`, prompt `query_builder.v1`, the `query_spec` kind, form, propose and start-over. The mock puts an unmapped
  phrase in `notes` and never makes a filter of it (`Could not map: "in the US"`, tested at the rule, the agent, the API and the UI).
  The strict-schema test has the agent; the live test has the case and `MAX_CALLS = 14` (not run: no Azure here).
- **T3** `query_runs`, runs, pages, files, usage in reports and the audit. The read-only savepoint is `SELECT set_config(...)` rolled
  back with the savepoint, so a run can then write its own row in the same transaction. A temporary table may be written in a read-only
  transaction; a real one may not (tested on `notifications`).
- **T4** saved queries, versions, archive, the column-removed path. A `labels` column (key to label at save time) was added to
  `saved_query_versions` so a column that has left the product can still be named in words.
- **T5** the consumer UI (S1 to S5), `formatUtc()` in `format.ts`, `query.css`; the preview endpoint, step, constant and page are gone
  (`tests/test_no_orphan_preview.py`). The demo's stories: operator 2 passed, demo 1 passed (it now runs Riley's path), PoC 1 passed.

### Deviations from this plan (all small; none loosens a rule)
1. The preview's removal moved from T3 to T5, so no commit has a UI that asks for an endpoint that is gone.
2. Model down is the existing generic answer (503 `The model did not answer`, from `main.py`'s `LLMUnavailable` handler), not
   `external_agent_unavailable` (that is for the external agent port).
3. The mock's note does not explain *why* ("Country only holds ALL"): it cannot know a phrase means a column. The note quotes the words.
4. `Start over` after edits asks once inline (a short alert with two buttons) instead of a browser `confirm()`.
5. The product-page test rewrite (`ProductView.test.tsx`) and `format.ts` were written with or before their tests, not after a shown
   failure; every other new test was shown failing first. Two small test files were patched once through a Python one-liner instead of
   the file tools (a rule slip, repaired and not repeated).
6. `QueryProductNotFound`, `QueryNotEntitled` and `NoReleasedData` sit beside `product_page.ProductNotFound`; the old `NotEntitled` and
   `NoData` of the product page went with the preview.
7. The HTTP body for "nothing released" is `no_released_data` on every way to rows (the old downloads said `no_data`).
8. Existing tests touched because a list they enumerate gained an entry or a name changed: `test_mock_rules`, `test_prompts`,
   `test_domain_models`, `test_azure_strict_schemas`, `test_migrations`, `test_api_consumer_products`, the consumer UI's product and
   shell tests, and the stories' consumer steps.

## 15. The questions as asked (kept for the record; each had a default)

- **Q1. The demo data cannot answer "in the US".** `COUNTRY` is `ALL` in all 70 rows, and the seed glossary has no sector, P/E or
  country element, so the demo story depends on the glossary requests it already makes. *Default:* keep the fixture; the agent
  **never invents a filter**, so "in the US" becomes a note (`Not applied: "in the US". Country only holds ALL.`), which shows
  AI-proposes-people-decide honestly; the result is the Technology rows with P/E above 20 (10 of the 15 Technology rows in the
  file, counted from the fixture). *Alternative:* add a
  real country to the fixture file (regenerate the xlsx and fix every test and story that counts its rows or reads `ALL`): more
  work, and it changes data other phases verify.
- **Q2. Proposal row or not.** *Default:* a `query_spec` proposal approved by the requester (your "A2, approver requester"), which
  needs the one new kind in 0045. *Alternative:* a read-only agent (no proposal row, the person's Run is the only confirmation,
  recorded in `query_runs`), with no change to `proposals` at all. It is smaller, but a query would not be an approvable item.
- **Q3. Archive is final.** *Default:* no un-archive in this phase (assumption 12). Say so if you want it.
