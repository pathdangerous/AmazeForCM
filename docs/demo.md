# Demo: from a file to released data, a second delivery that drifts, its exceptions fixed, and the audit (15 minutes)

Covers phases 7.12 to 7.27 (7.27 replaces the consumer's data preview with **Get this data**: the whole table, or a part of it that an agent proposes as chips and you edit, with a paged result, CSV and Excel, and **My saved queries**; row "24-26" and "What Get this data does and does not do (7.27)"; run `alembic upgrade head` (0045) on dev and on Replit first; 7.26 adds **three personas**, Operator, Exceptions and User, and the `exception_manager` role: see the paragraph below the next one and "What changed in 7.26"; 7.24 adds **Monitoring** (Overview) and the **Exception manager** (Operate): one row per registered feed, and one row per exception group across feeds; see row "10-12" and "What Monitoring and the Exception manager do and do not do (7.24)"; no migration; 7.23 adds the **Impact panel** before an approval that touches a live feed, a **notice to each affected consumer**, the feed page's **Impact** tab and a check that **this data may already exist** on upload: see rows "20-21" and "21-22" and "What the impact panel does and does not do (7.23)"; run `alembic upgrade head` (0041) on dev and on Replit first; 7.19 adds a **glossary upload** and **Add element**, and a column added after the first release that joins the product: see rows "18-19" and "19-20"; 7.18 adds a read-only **Settings** page and a seam for in-house data agents: see row "17-18"). Phase 7.17 adds the **code pipeline**: before the owner can approve a go-live, the generated code of
the configuration goes through commit, SQL parse, sandbox rule check and a test load, and the go-live needs a **passed** run
(see the rows "7-8" and "9-10", and the section "What the code pipeline does and does not do"). Phase 7.16 adds **demo history** (`python -m core.seed --demo-history`: 21 past days through the
real pipeline, the same rule failing every Monday, so Reports has numbers and one weekday pattern), **Preview today so far**
on Reports (counted like a report, never stored) and the **recorded erase of old profiles** (History on the feed page; the
audit lists it). Phase 7.15 adds **Reports** (a daily and a monthly report per data owner and data steward, made
every morning, numbers counted by code, an optional narrative apart from them), recurring failure patterns, and the monthly
**Audit** with a CSV. Phase 7.22 **removes Run all agents** (7.13): the onboarding is mapping first, then glossary requests
(see "What changed in 7.22" below). **Before pulling 7.22, finish or delete every open onboarding** (a feed is deleted from its
page, "Delete feed", which keeps a record; the Playwright story rebuilds its own schema, so it has none): a session started in
the old order or in chain mode is not carried over. Run `alembic upgrade head` (0040) on dev and on Replit. Phase 7.14 adds
**Exceptions**: the rows a held load's rules flagged, grouped; an agent proposes one fix per group; a person approves in
bulk; the held file is rerun as a new, recorded load.

Mock provider (the default): every answer is the same each run. To show the real model instead, start the API with
`DEV_LLM_PROVIDER=azure_openai` (the actions and wording then come from the model; everything else is unchanged).
**Phase 7.26: three people, each doing their own job.** With four-eyes off the picker (top right) shows three personas, each with
one line under it: **Operator** (Olive Operator: onboards a feed, approves its mappings, go-live and, as the registered owner, the
waiver step), **Exceptions** (Eden Exceptions: Monitoring, the Exception manager, fixes, reruns, deliveries, defects, Load now)
and **User** (Riley Requester: the consumer app). Run `alembic upgrade head` (0043 and 0044) on dev and on Replit first. Eden holds
`exception_manager` and `operations`; Olive holds the onboarding roles and **not** `operations`, so held-load and missing-delivery
notices reach Eden's bell, and the owner steps (a waiver waiting for the owner, go-live) reach Olive's. Riley sees the product and
its notices. The script below says who does each row; where it does not, it is Olive. See "What changed in 7.26".

Start as Olive Operator (backend-ui). Files: `fixtures/synthetic/Synthetic_Security_Master.xlsx` (version 1) and
`fixtures/sources/Synthetic_Security_Master_v2.xlsx` (version 2: a new column BEST_FCF, BEST_BPS and BEST_CAPEX swapped,
BEST_DPS sent as text, eight negative BEST_SALES rows; made by `scripts/make_security_master_v2.py`).
The same path is the Playwright story `e2e/tests/demo_story.spec.ts`.

## The script

| Min | Say | Do | Show |
|---|---|---|---|
| 0-1 | "Agents propose, people decide, rules execute." | Onboard a file: upload version 1. At **Create the feed** answer **Recurring feed or one-time load?** (7.21: there is no default and the button waits): choose **Recurring**, **Business days**, **07:00**, **60** minutes wait period, then confirm. (7.22: there is no **Run all agents**; the agents run one step at a time.) | The nine steps: Profile, **Mapping**, **Glossary requests**, Transformations, Rules, Go-live, First load, Product ready. Nothing is loaded yet. |
| 1-2.5 | "The profile in a business user's words." | Profile step. | Records that are incomplete, how many columns already match the glossary. **Actions**: each marked "agent applies" or "I'll do it". Select (approve) or reject each; add one of your own ("Add action"). The "I'll do it" ones become a to-do list on the feed. Approve: the profile registers the feed (owner, licence, visibility) and asks the glossary builder **nothing**: the next step maps to the glossary that already exists. |
| 2.5-3.5 | "Map to the glossary you have first. What does not fit is a person's call." | **Mapping** step. Read the proposals; **hover or Tab to an element name** (the link) to see its definition, data type and aliases; press Enter or click to open it on the Glossary page. The list **Cannot map: no glossary element fits** names each column no element fits, with its reason. Press **Ignore** for one (or **Ignore all undecided**) and **Request glossary element** for the others (or **Request all undecided**); the story ignores one column and requests the rest, so the later drift and exceptions have their columns mapped. | Each cannot-map column says **Undecided**, **Ignored: left out, not loaded** or **Glossary element requested: waiting for the glossary owner** in words. **Approve & next** says "N columns cannot be mapped" until every one has a choice. Nothing is loaded for an ignored or requested column, and neither blocks go-live. |
| 3.5-4.5 | "Request it, approve it, and the column is mapped." | Approve the mapping step. **Glossary requests** step: the builder's element for each requested column (only those columns were asked about). **Approve & next**: the element, then the column's mapping (a proposal made by code, by the person who pressed Request, no model call) are approved by you, as glossary owner and as steward. | The element is in the Glossary; the column is mapped to it. A person without the glossary owner role could not approve it: it would stay **pending**, the step would still end, and the column would show **waiting for glossary (not loaded yet)** on the completion report, the feed page and the product page. Cleaning steps appear only for columns whose action was selected; a transformation a person rejected with a reason is not proposed again for that column. |
| 4-6 | "A person can always add, edit or reject." | Rules step: **click a rule to see its rows** (press **Show rows**), then Escape. **Add a rule by hand** (it is back-tested before it is accepted; a failing SQL is refused with its reason), **edit one agent rule** (it is back-tested again), **reject one**. | **Show rows** (7.20) opens the data the rule checked, run on the feed's file as a draft: the rule's columns are marked, each cell is green (passes), red (fails) or amber (waived) and says so in words, and the header says "N of M rows fail" with **Show failing rows only**. The same button is on the chain review and the feed page; on an approved rule it shows the newest load's flags. No model is called and nothing is written. Items say "added by Olive Operator". The timeline shows who made each. No model call is made for a hand-made item. |
| 6-7 | "Before go-live: what is done and what is not." | Go-live step. | The **completion report**: mappings done, pending and left out; transformations; each rule with its back-test; actions by agents vs by hand; items by agents vs by hand. |
| 7-8 | "The code that will run, versioned, and checked before it can go live." | On the go-live summary press **Run pipeline** (the **Pipeline** panel), read its four stages, then approve go-live; open the feed page, section **Generated code**. | The pipeline: **commit** (the code is committed to a git repository of its own, one folder per feed; the short commit hash is shown), **SQL parse**, **rule check** (the sandbox's own check of each rule), **test load** (a dry run of the engine on the feed's file: nothing is written). "Latest result: Passed". Version 1: staging DDL, load and curated SQL, each rule's SQL, README; under it the run that passed, with the same commit hash. The engine runs exactly these statements; the version is pinned by the go-live and cannot be edited. Release the first load; the consumer sees the product. |
| 8-9 | "The source sent a changed file." | Feed page, Loads: Olive chooses the new file (version 2: the backend team stores files); then **switch to Eden Exceptions** (Load now is operations' job) and press Load now; back to Olive. | **Drift**: one new column, BEST_FCF (parked, not loaded); two columns swapped (information only: columns are matched by name); BEST_DPS now arrives as text (type DOUBLE to VARCHAR; it still casts, so the file loads); eight negative BEST_SALES rows, so "best sales is not negative" flags more rows than before. Each finding has an action, proposed by rules (no model). Select "map new column". |
| 9-10 | "Agents propose the update; a person approves; version 2." | All on screen, as Olive Operator: **Glossary tab**: approve BEST_FCF's element. **Feed page, Mapping**: Propose mappings, pick and approve BEST_FCF's element. **Go live**: Prepare, then press **Approve go-live** first: it is refused in words ("Run the pipeline on the Code view first"), nothing is written. Press **Run pipeline**, then Approve go-live. **Generated code**: version 2, Compare with version 1. | The diff names `curated.sql` and `README.md`: BEST_FCF is now loaded. Overview: switch Daily / Monthly; the drift event and the actions applied by agents vs by hand are counted. |
| 10-12 | "Flagged rows become exceptions; agents propose fixes; people approve; the file is rerun." | **Switch to Eden Exceptions.** Her **bell** has "Load held" (and, in a real day, "Delivery late" and the missing-delivery notices). **Overview, Monitoring** first: the feed is **Red** ("Latest load held": version 2 scored 88.6, below the threshold of 90). Then **Operate, Exception manager**: choose the feed and, in **Load**, the newest held load (feed, received date, code version; the seeded Monday loads stay held), **Select all on this page**, press **Propose fixes** (the agent is asked about every open group of each selected load), select all again, press **Approve selected fixes** (Eden's step; the referral and the transformation are resolved, the waiver now **waits for the owner**). **Switch to Olive Operator**: her bell says "Waivers wait for you ... as the data owner"; on the Exception manager choose the **waiting owner** chip, select the groups, **Approve selected fixes** (the registered owner's step; Eden, who is not the owner, could not). **Switch back to Eden**: her bell says "Waiver decided". Approved fixes make the groups *resolved*, which the default list hides: press the **resolved** chip, select the groups, type a reason, press **Rerun held load**. Last, **Monitoring** again: no longer red (green, or amber if the delivery came after its 07:00 window). The feed page's own **Exceptions** section does the same for one load, and Monitoring's cells link to it. | Groups of flagged rows by rule and value pattern (digits 9, capitals A), with counts and sample rows; one fix per group, each marked agent or "added by", with who decides next (a waiver: **the exception manager, then the owner named at registration**; since 7.26 these are two people, Eden and Olive, and it was the data steward until 7.25). The held load stays **held**. The rerun is a new load: "Rerun of load ...: reason" in Loads; **Rerun released: trust 97.1 (it was 88.6); 6 rows waived**; the certification says "waived (counted as unflagged)". The owner is notified at each step. |
| 12-13 | "Counted by who did it." | Overview. | **Exceptions**: fixes approved by agent proposals and by hand; groups open and waiting for the owner; reruns released and still held. |
| 13-14 | "A report every morning; the numbers are code's, the words are the agent's." | **Insights, Reports**: press **Make yesterday's report (data owner)**, open it. | The **Narrative** (written by the ReportSummariserAgent, logged) sits apart from the **Numbers** (loads, held, rows, flagged and waived rows, trust, open groups, waivers, reruns, drift, **recurring patterns** with their dates as evidence, groups **referred to the provider** once each). The demo's loads are today, so yesterday's report is quiet; the job makes one for every owner and steward each morning and on the 1st the month's. **New version** makes version 2: the numbers fingerprint is the same. A narrative that states a figure the report does not hold is refused and the report is kept without it. |
| 14-15 | "Every decision, who made the item, which code ran." | **Insights, Audit**: this month. Filter by feed or person. **Download CSV**. | One row per decision (who, role, approved or rejected, the item, **agent (ExceptionFixAgent)**, manual or system), the **code version** in force, **(waiver)**, and the **rerun** with who started it and why. The CSV has the same rows; a cell that starts like a formula is quoted. |
| 15-16 | "Three weeks of history, through the real pipeline." | In a terminal: `.venv\Scripts\python -m core.seed --demo-history`. Then **Insights, Reports**: **Preview today so far (data owner)**, then **Make yesterday's report (data owner)** and open it. | The seed ran the daily pipeline (fetch, step 12, the engine, steps 15 and 20) for each of the 21 days before today, with a clock and a connector it injected; no row was written by the seed itself, so every guard held. The same rule (`best_sales_not_negative`) failed on every Monday: three held loads. The **preview** is today so far, marked "Preview: not stored" (no report, no notice, no model call). Yesterday's report now has **loads, rows and a trust score**, and **Recurring failure patterns** shows `best_sales_not_negative` "every Monday: 3 of 3 loads" with the three dates. |
| 16-17 | "Old profiles go through one function, and it leaves a record." | Feed page, **History**. | Each profile says why it stays ("kept: its registration", "kept: it is the latest", a sign-off, a glossary run, a load's arrival, a code version, a report). When older profiles nobody points to exist, the panel offers: **Erase profiles older than** (a select), **Why it is erased**, **Erase**, **Confirm erase**. The erased entries stay in the list as "Profile 2: erased by Olive Operator, date: reason", and **Audit** lists the erase with who, why and which versions. In the demo, press **Profile again** twice (profiles 2 and 3), then erase the profiles older than profile 3: profile 2 goes, profile 1 (registration) and profile 3 (latest) stay. |

| 17-18 | "A seam for the in-house data agents: nothing is called yet." | **Operate, Settings**. | A read-only table of every agent: its autonomy, who approves it, and its provider (here `mock`). The line above it says `EXTERNAL_AGENT_FOR is not set`. No key, URL or button is shown. With `EXTERNAL_AGENT_PROVIDER=hexaware` and `EXTERNAL_AGENT_FOR=MappingAgent`, that one row reads `external`; the Hexaware adapter is still a stub, so asking that agent for a proposal answers 503 `external_agent_unavailable` and writes nothing. |

| 18-19 | "The glossary is the base for auto-mapping, so it is easy to fill: a file of elements, and every row is a proposal." | **Glossary** tab: **Download template** (the six columns), then **Upload glossary file** with `fixtures/glossary/sample_upload.csv`. Filter by label. Tick all pending rows, **Approve selected**. Then **Add element**: key `best_roe`, a name, a definition, **Propose this element**, and approve its row. Insights, **Audit**. | Six rows, one of each label: **new** (`payout_ratio`; it was `dividend_yield` until 7.37c made that an alias of `eqy_dvd_yld_ind`), **update** (`close_price`: the definition differs; it says "used by N mappings" when mappings use it), **unchanged** (`open_price`), **invalid** (a key with a space), **alias_conflict (close_price)** (`closing_price` already belongs to `close_price`: it has no checkbox and cannot be approved) and **duplicate_in_file**. Only the new and the update row got a proposal. After the approval the glossary has `payout_ratio` at version 1 and `close_price` at version 2 (version 1 is kept); nothing was edited in place. **Audit** lists both uploads (who, the file, the counts) and the three decisions. No model was called. |
| 19-20 | "A column the source added later joins the product." | After version 2 is released (the rerun in minute 10-12), open the consumer app as Riley Requester: **Catalogue**, the security master product, then **Get this data**, **Show table** (7.27: the page itself shows no rows). | The data dictionary and the whole table have **BEST_FCF**, in the place the file has it. Older releases show it empty. People who asked for this feed are told "<product> gained column <name>" once; an element a mapping no longer names stays on the product (nothing is deleted) but is left out of the page, dictionary, table and downloads. |
| 20-21 | "Before you approve a change, you see what depends on it." | The story first makes Riley a consumer (the owner grants access: `python -m e2e.demo_consumer syn_security_master`; in your own run, any user with a grant on the product or a request that selected the feed is one). Feed page, **Drift**, the action **accept type change** (BEST_DPS, DOUBLE to VARCHAR). Read the **Impact** panel above **Select**: **Breaking**, the product, BEST_DPS with its element, "1 consumer: Riley Requester" (more when more people asked). **Select** is disabled until you tick **I have seen the impact**; then press it. Open the consumer app as Riley, **Notifications**. | The panel is the same at every approval that touches a live feed: a drift action, a mapping on the feed page, the glossary file's update rows, **Change schedule**, **Approve go-live** (version 2 and later), **Pause** and **Delete**. A new column (informational) and a rule that flags more rows need no tick. Riley's bell says "BEST_DPS in <product> changed type" **once**; when version 2 was held for its exceptions Riley was also told "<product> was not refreshed today" (instead of the feed code the team sees). The feed page's **Impact** tab draws file, feed, mapped columns, product and consumers, and lists the recent changes with who approved each and how many were told; **Glossary** says "Used by N feeds, M product columns" for each element and lists them in its detail. |
| 21-22 | "Does this data already exist?" | **Onboard a file**, choose `fixtures/synthetic/Synthetic_Security_Master.xlsx` again. Read the panel above **The feed**. Press **Continue onboarding**, name the new feed, answer the schedule question and create it; open the onboarding's **Timeline** tab. | "N% of these columns are already loaded by syn_security_master, product: ..." with the columns matched, and, when the same file was received before, "This exact file was already received by ...". Two choices: **Open the existing product** (its feed page) or **Continue onboarding**. It never blocks: **Create the feed** works either way. The timeline lists `overlap_choice` with the feeds shown. |
| 24-26 | "Ask for a part of the data in words, and keep what you asked." (7.27) | As Riley (the consumer app), open the security master from **Catalogue**. The page shows what it is, the owner, the release time in UTC and the columns with their definitions, and **no rows**. **Get this data**, **Ask for a part**. Type `Technology stocks in the US with P/E above 20: ticker, name, sector, P/E`, press **Build my query**: read the note, then **Start over**. Type `Technology stocks with P/E above 20: ticker, name, sector, P/E`, **Build my query**, change the P/E chip from 20 to 25, press **Show result**, then **Download CSV**, **Save query** as `Tech high P/E`, open **My saved queries** and press **Run on latest data**. | The first request shows `Could not map: "in the US"` and two filter chips only (Sector = Technology, P/E > 20): no country filter was made up. The second shows "Proposed by the query assistant. Nothing runs until you press Show result." and no note. After the edit: **4 rows match of 70 in the table**, "As of the release of ... UTC", the same four rows in the CSV, then `Saved as "Tech high P/E"`. From My saved queries the same four rows come back as `Result of "Tech high P/E", version 1`. The audit lists the CSV and, as Riley's decision, the proposal (`edited`). |
| 22-24 | "A problem is recorded once, with its evidence, an owner and a lifecycle, until it is closed." | As Eden, in the Exception manager (minute 10-12), before **Propose fixes**: open version 2's `best_sales_not_negative` group and press **Raise defect**, then **Draft with the agent** (the DefectDrafterAgent reads the evidence and fills the title and the description; nothing is raised), read them, press **Raise**. Open **Govern, Defects**, open the new defect, **Assign** it (to Olive here; only the exception manager assigns, moves, grades or reopens a defect, while any backend role raises one or comments), press **Start work**. Carry on with the fixes and the rerun. Back on the defect: **Mark fixed**. | The defect is **DEF-nnnn**, open, with the evidence copied when it was raised (the load, the rule, the pattern, the rows flagged, sample rows) and a due date from its severity (critical 1 day, high 3, medium 7, low 14). Its severity defaulted from the 7.23 impact. **Monitoring** and the **Operations overview** show it among the open defects by severity. After **Mark fixed** the page says **Next load passed: verify?**: the rerun is the first released load of the feed since the defect was raised, and the rule flags no row in it once the waivers are counted. **Mark verified**, then **Close**. The timeline says who did each step. The feed page has a **Defects** tab with the closed ones one chip away. If the same group fails again after the close, the defect says **Recurred** and offers **Reopen**. |

## What the defect repository does and does not do (7.25)

- **A defect is a record, not a proposal.** No agent raises one: the DefectDrafterAgent (A1, read only) only drafts the words, logged like
  every model call; a person presses **Raise**. Nothing about a defect needs an approver, and no existing guard changed.
- **One defect per source.** A source is an exception group, a drift finding, a held or failed load, a failed pipeline run, a missing or
  late delivery, a group referred to the provider, a recurring pattern, a rule that fails load after load, or a defect entered by
  hand. Raising a source that already has an open defect answers `already_open` with its number and adds that occurrence to its
  timeline. The database refuses a second open defect on a source, a move that skips a step, a move out of a closed or rejected
  state (other than **Reopen**), a duplicate that names no other defect and a won't-fix with no reason.
- **Lifecycle.** open, assigned, in progress, fixed, verified, closed; or rejected, duplicate or won't fix from any open state;
  **Reopen** takes a fixed, verified or closed defect back to open. Every change is an event with who and when; the current state is
  read from the latest events. Defects and their events are never edited or deleted, and they outlive a deleted feed.
- **Severity** defaults from the 7.23 impact (breaking: high; changed: medium; nothing: low) and a person may change it; critical is
  only ever chosen. **SLA**: due = raised + the days of the current severity (`DEFECT_SLA_DAYS_*`, 1, 3, 7, 14); overdue is marked.
- **Suggested** (code, no model): a group referred to the provider, a recurring pattern, two or more missed deliveries in seven days, a
  rule that still fails the newest three loads in a row (after waivers). **Dismiss** is recorded once per source and occurrence.
- **Notices**: the owner (the feed's registered owner) and the assignee are told once of a raise, an assignment and a status change
  (never the person who did it). A comment, a severity change and `already_open` tell nobody.
- **Monitoring** and the overview show the open defects by severity and how many are overdue; they never turn a feed red or amber. The
  **audit view** lists every raise, assignment, move, severity change and reopening of the month; a report's numbers say how many
  defects were raised and closed in the period and how many were open and overdue at its end.
- Not built: who may act is any backend role (no second person to verify), editing the SLA in the screen, email, attachments, bulk raise.

## What the impact panel does and does not do (7.23)

- **No model is called.** The impact is computed by code from the tables: the feed's product and its columns (each with the source
  column it comes from), the consumers (people who asked for the feed, and users granted its product; the product's owner is
  shown apart), and for a glossary element every feed that maps it and every product column built on it. Reports and recurring
  failure patterns that name a feed are listed with its dependencies (`GET /api/amaze/feeds/{id}/dependencies`), never notified.
- **Severity.** **Breaking**: a column consumers have disappears or changes type, a mapping leaves the product, an element's data
  type changes, the feed is deleted. **Changed**: an element's definition or unit changes, rules or cleaning steps differ in the
  next code version, the feed is paused or becomes one-time, a load is held, a delivery is missing. **Informational**: a new
  column, a column waiting for the glossary, a schedule that stays recurring, a late delivery.
- **The tick is the browser's.** A breaking impact needs "I have seen the impact" before the approve button works; the API
  accepts the same approval without it and no approval rule changed. While the impact is being read the button waits; if it
  cannot be read, the panel says so and the button works.
- **Notices.** When a change with impact is approved (a rejection never notifies), a load is held, or a delivery is missing,
  each affected consumer gets **one** notice naming the product and the columns; informational changes are recorded, not sent.
  `impact_records` (migration 0041, append-only, no foreign key so it outlives its feed) holds one row per change and feed with
  who approved it and who was told; its unique key is why a retry, a reload or a rerun tells nobody twice. A deleted feed keeps its
  own "Feed deleted" notice. The team (operations, the backend team and the owner) still get "Load held: <feed code>".
- **Not built:** telling the people who hold a granted role, a digest, email, blocking an approval on a breaking impact, an
  impact history from before 7.23 (the tab fills from the first approval), and an "Open the existing product" that opens the
  consumer app (it opens the feed page; the marketplace is a separate app).

## What the glossary upload does and does not do (7.19)

- Rule 1: each `new` or `update` row is a **proposal** (kind `glossary_import`, made by a person, no model, no feed) that only
  the glossary owner approves, one approval row per item, by the person who clicks (**Approve selected** / **Reject selected**;
  a rejection needs a note). Rule 7: an approved row is version 1 of a new key or the next version of the key, never an edit in
  place; mappings keep naming the element by key and are left as they are.
- A file is a CSV or an XLSX (first sheet) with the columns `key, name, domain, data_type, definition, aliases` (aliases
  separated by `;`), at most `UPLOAD_MAX_MB` and 2000 rows. A file with a missing column, too many rows or the wrong type is
  refused in words and nothing is written. The domain must be one the glossary already has.
- A row that cannot be approved at decision time (an alias another element took meanwhile, an element that changed since the
  upload) is refused for that row only; the others of the same request are decided. The database refuses the same things.
- Not built: deleting an element or an alias, a new domain through a file, a model reading the file.
- Run `alembic upgrade head` (0038) on dev and on Replit before showing it.

## What the code pipeline does and does not do (7.17)

- It runs on the **generated code of the configuration now** (never hand-edited text) and records one row per run: the four
  stages with their logs, the commit hash and a typed result: `passed`, `failed_at_commit`, `failed_at_sql_parse`,
  `failed_at_rule_check` or `failed_at_test_load`. A failed run is shown, with the later stages "skipped"; it is not an error page.
- A new go-live needs a **passed run of the code it pins** (matched by the code's SHA-256). The step refuses first
  (409, "Run the pipeline on the Code view first"); the database refuses a go-live that got past it. Changing a mapping,
  rule or transformation changes the code, so the run must be repeated. A run of the same code adds no new commit.
- The code goes to a git repository **of its own** (`PIPELINE_REPO_ROOT`, default `data/pipeline-repo`, git-ignored; the Playwright
  API uses `data/e2e/pipeline-repo`), never to this project's repository. It needs the git command line; without it the run
  says `failed_at_commit` and why. `PIPELINE_PROVIDER=azure_devops` is a stub until the Azure move.
- The test load is **dry**: the engine reads the feed's latest fetched file and nothing is written (no load, no record, no
  notice). The go-live's own recorded test load (step 11) is unchanged.
- No model is called anywhere in the pipeline. Only the backend team runs it; the owner approves.

## What the schedule and the Deliveries tab do and do not do (7.21)

- **The question.** "Create the feed" asks **Recurring feed or one-time load?** and a recurring feed also how often (every
  day, business days, weekly on a weekday, monthly on a day 1 to 28 or the last day), the expected time, the minutes of wait period,
  the time zone and whether the owner is told when a delivery is missing. It is written with the feed, in the same
  transaction, as version 1. A feed made before 7.21 shows **Schedule not set** with a **Set schedule** button. The feed
  page's **Schedule** section has **Change schedule**: a new version, never an edit; who and when are kept and the
  **Audit** view lists each change. Run `alembic upgrade head` (0039) on dev and on Replit first.
- **What "late" means.** Expected time plus the wait period is the deadline; a delivery after it is **late** by the minutes after the
  deadline, and none by the end of the wait period is **missing** (before it, **awaited**). The time compared is when Amaze received
  the load, not when the source sent it: the daily job runs once at 06:00 UTC, so a feed expected earlier than that shows late by
  construction. A change of schedule applies from the moment it is made; earlier deliveries are still judged by the schedule
  in force when they were due.
- **Statuses.** Each cell of the calendar is one expected delivery: **On time**, **Late N min**, **Missing**, **Held** (the
  load was held), **Resent, quarantined** (the same file again) or **Awaited**; each is a fill and the words. A file that
  arrives when nothing is due (a weekend file of a business-days feed, or a second file for one delivery) is listed under
  **Unexpected deliveries**, never as late or missing. A one-time feed shows its loads and **One-time load**, nothing late or
  missing.
- **The history.** The demo history makes files at 07:20 (on time), one Tuesday to Thursday on which the source does not answer
  (**Missing**), and two weekdays at 10:30 (**Late 150 min**), so the tab shows 2 late and 1 missing; the weekend files of the
  business-days schedule are the unexpected ones. `python -m core.seed --demo-history` now prints "20 days loaded ... 2 came
  late, 1 day with no delivery". The story opens the tab right after the seed, and the operations overview ranks the feed.
- **The alert.** The daily job tells the feed's owner once for each missing delivery of the last 7 days
  (`delivery_alerts`: one row per feed and due time). No model is called anywhere in this phase.
- **The marketplace** says **Updated daily**, **Updated on business days**, **Updated weekly**, **Updated monthly** or **One-time
  load** on the product page, from the feed's schedule.

## What the demo history and the profile erase do and do not do (7.16)

- **Run order.** Onboard the security master and release its first load (minutes 0-8), then run the seed, **before** you
  load version 2 and approve any waiver: an approved waiver applies to every later scheduled load, so a Monday seeded after
  it would be waived, not flagged. (The story does it in this order; the three held Mondays then sit beside version 2's
  held load in Exceptions.) `python -m core.seed --demo-history`
  refuses in words when the feed, its go-live or its file is missing. Run it again and it changes nothing (a day that has a
  scheduled load is skipped). Run `alembic upgrade head` (0036) on dev and on Replit first.
- **What it writes.** Only what a delivery writes: one fetch, one load with its arrival, stages, records and certification
  for each of the 21 days, and the notices a load in hypercare sends (one for each load). The loads' `received_at` is the injected
  day (09:00 UTC; from 7.21 the command uses 07:20, and one day has no load and two come at 10:30, see 7.21 above); every other
  time column is the database's own, so a certification of a past load says it was made today.
- **Why a Monday.** Any 21 consecutive days hold three Mondays, which is the pattern threshold (3). The Monday files carry
  eight negative `BEST_SALES` values (8 of 70 rows: trust 88.6, held); every other day is clean for that rule, and each
  day's `RECORD_DATE` is that day (otherwise the provider date would repeat). The file's own duplicate tickers make
  `duplicate_key` and `one_row_per_ticker` fail on every load: Reports lists them once under **Fails on every load**, not as
  a pattern for each weekday (a weekday, day or date pattern needs failures on some loads and not on others). If the feed was
  onboarded with other rules the seed says so and no pattern appears.
- **Profile again** (feed page, History) runs step 02 on the latest file as a new profile version and writes no sign-off.
  It is taken only when the file has exactly the feed's current columns (otherwise it answers with the added and missing
  columns: a changed structure goes through the load, step 12). The story presses it twice after the seed, so profile 2 is
  one nothing points to; it erases the profiles older than profile 3, and History then reads "Profile 2: erased by ...".
- **The preview** is numbers only: no narrative (that needs a logged model call), no stored row, no notice.
- **The erase** is `amaze_erase_profiles(feed, before, reason, by)`, the only way a profile is deleted. It keeps the latest
  profile and any a registration, sign-off, glossary run, arrival, code version or report points to. A profile is a
  measurement of a file, not configuration, so this is an exception to rules 1 and 7 like 7.9's feed delete (CLAUDE.md names
  it). The record (`profile_erasures`) is append-only and outlives the feed. Nothing to erase is an answer, not an error.

## What Monitoring and the Exception manager do and do not do (7.24)

- **No model call is added and nothing new is stored.** Both pages read tables that exist (schedules, deliveries, loads and their
  certifications, exception groups, drift, pipeline runs, impact records). **Propose fixes** is the existing ExceptionFixAgent,
  through the feed page's endpoint, logged as before; every approval is a person's, through the same endpoints and the same
  approver rules (a steward cannot take the owner's step: the server refuses and the page shows the refusal).
- **Exception manager.** One row per exception group of every *held* scheduled load, any age. Status: open, fix proposed, waiting
  for the owner, referred to the provider, resolved, rerun held, rerun released. The list hides *resolved* and *rerun released*
  (closed) unless you choose their chip; the chips always show all seven counts. Age is days since the first load of the rerun
  chain. The three bulk actions call the feed page's endpoints **once per load** and show each load's own outcome or refusal.
  Because the propose endpoint asks about every open group of a load, **Propose fixes covers the whole load, not only the
  selected groups** (the page says so). Approve sends only the selected groups that have a fix waiting and says how many it left.
- **Monitoring.** One row per *registered* feed (a paused feed is not listed) for a UTC day. Delivery: on time, late N min,
  missing, awaited, unexpected, none due (added: a Sunday for a business-days feed is not an alarm), not scheduled, one-time.
  **Red**: the delivery is missing, or the latest scheduled load is held (a breaking structure change is one such hold).
  **Amber**: the delivery is late, exception groups are open, or the last pipeline run did not pass. Otherwise **green**. Open drift
  findings are shown but do not colour a row. An older held load that a later release followed is amber (open groups), not red.
- **A past day** is read as of its end for deliveries, loads, held loads and pipeline runs; fix decisions and drift findings are
  as they stand now (the page says so). The page reads again every 60 seconds on today's date, and Pause stops it.
- Not built: a Propose-fixes-for-these-groups-only endpoint, a server bulk endpoint, paused feeds on Monitoring, notifications from
  these pages.

## What Exceptions does and does not do (7.14)

- An agent never changes data (rule 1): it proposes; a person approves; no record is ever updated. A waiver is read by the
  engine at the rerun and written into the NEW load's records (`waived`, never `flags`); the held load's records stay as
  they were. Waivers are not pinned by the go-live; a transformation fix is, so its rerun waits for the owner's go-live
  (`rerun_needs_go_live`).
- A rerun is recorded (`rerun_of_load_id` and a reason, checked by the database). Step 12 leaves out only the held load's
  own hash: any other resend is still quarantined. A held load that is rerun again needs something resolved since.
- Run `alembic upgrade head` (0033 and 0034) on dev and on Replit before showing it.

## What "Get this data" does and does not do (7.27)

Run `alembic upgrade head` (0045) on dev and on Replit first. The consumer page no longer opens on a preview. It says what the data
is (the owner's description), who owns it, **when it was last released in UTC** ("Updated daily, last released 2026-12-01 07:12
UTC"), its size, its trust score and its columns with their definitions. Under that, **Get this data**:

- **Whole table**: **Show table** (the first rows, paged, with the count and the release they come from), **Download CSV**, **Download
  Excel**. The file is the same rows in the same column order as before, now made by the same compiler as every query.
- **Ask for a part**: describe it in words (500 characters at most). The **QueryBuilderAgent** (A2) proposes a structure: columns,
  filters and sort, shown as **chips** you edit (remove a column, add one, change a filter's operator or value, add a sort). **Nothing
  runs until you press Show result**, and what runs is the chips as they stand: the agent never writes SQL and nothing it says is
  executed. **Build it myself** starts from every column with no agent. **Start over** rejects the proposal.
- What the agent cannot map is **said, never guessed**: "Technology stocks **in the US** with P/E above 20" gives the note `Could not
  map: "in the US"` and no country filter, because the file's Country holds only ALL (the demo asks for this once).
- The **result** says how many rows match of how many are in the table, the release it ran on, and pages through them against that
  release (a newer release in the meantime does not shift your pages). **Download CSV** and **Excel** are the whole result, in the
  product's column order, up to `QUERY_MAX_ROWS` (200,000): above that the page says so and asks you to ask for a part. A query
  stopped at `QUERY_TIMEOUT_SECONDS` (20) says so too. **Save query** names it.
- **My saved queries** (top menu): **Run on latest data** runs the newest version on the newest release; **Edit** opens the chips and
  **Save as version N** writes a new version (the old one is kept); **Archive** hides it for good (the runs stay in the audit). If a
  column the query uses has left the product, it says so and **runs nothing** until you press **Run without them**, which also drops
  the filters and sorts on that column and says so in the result; the saved version is not changed.
- **Who may**: the same entitlement rule as before, checked on every call (a revoked grant stops a half-browsed result). An agent
  never decides it. Only released data is queried; a held load is never shown.
- **What is recorded**: every run is a row of `query_runs` (who, product, release, the spec and its hash, rows, milliseconds); a
  proposal you ran is approved by you in the audit, with the note `edited` when you changed it. **Reports** have a **Usage** line
  (queries, downloads, people, rows) and the **Audit** has a row for each download.
- Not built: OR between filters, totals and group by, relative dates, sharing or scheduling a saved query, un-archiving.

## What changed in 7.26 (three personas)

- **One new role**, `exception_manager`, and one new dev user, **Eden Exceptions** (`dev-exceptions`: `exception_manager`,
  `operations`). **Olive Operator** (`dev-operator`) keeps the onboarding roles and no longer holds `operations`. The other dev users
  are unchanged and are the four-eyes-on cast (Eden is in that picker too); Sam Steward does **not** get exception rights.
- **Moved to the exception manager:** Propose fixes, adding a fix by hand, rerunning a held load, the first step of an exception fix
  (waive, refer, or a transformation made for an exception group), and, for a defect, assign, status moves, severity and reopen.
  **Stayed open to every backend role:** raise a defect, dismiss a suggestion, comment on a defect. **Stayed with the owner:** a
  waiver's second step is the feed's registered owner (Olive in the demo), enforced in code and by `trg_approvals_d_waiver_owner`.
  So 7.14's "data steward, then the owner" is now **"exception manager, then the registered owner"**; a fix proposed before 7.26
  still names the steward and is still decided by one.
- **Pages:** nothing is hidden. A person who may not act sees the data and one line naming the role that does ("Proposing,
  adding and rerunning is for the exception manager", "Assigning, moving, grading and reopening a defect is for the exception
  manager"). Raise defect and comment stay for everyone.
- **Notices:** held loads, late and missing deliveries go to `operations` (Eden). The owner is still told about her own feed's held
  load (the registration, not the role). New: the exception managers are told "Waiver decided" when the owner approves or rejects
  one, never for their own step; the waiver notice to the owner says "as the data owner".
- **Database:** migration 0043 puts `exception_manager` in the three role CHECKs and lets an `exception_fix` name
  `(exception_manager, data_owner)` or `(exception_manager)` as well as the old shapes. No trigger changed, no row is rewritten.
  Downgrade stops while a row names the new role.
- **Menus and landing pages:** each persona sees its own menu first and lands on its own page. Olive lands on Onboardings; her menu
  is Onboard (Onboardings, Feeds) and Govern (Glossary, Defects). Eden lands on Monitoring; her menu is Overview (Monitoring,
  Operations overview), Operate (Exception manager), Govern (Defects) and Insights (Reports, Audit). Every other page is one click
  away under **More** (still readable, read-only where the role cannot act) and every address still works. The persona's name and
  one line about its job are at the top of the menu. Anyone else (the four-eyes-on cast) keeps the full menu. A persona lands on its
  page when no page is open, or when the page open is the previous persona's landing page; a feed page or a deep link stays.
- **Reports:** each exception manager has a daily and a monthly report of their own (all feeds), counting the decisions made in
  that role. Migration **0044** (run `alembic upgrade head` on dev and Replit: it goes to 0044).
- **Not done:** per-feed assignment of an exception manager, a second person to verify a defect.

## What changed in 7.22 (and what did not)

- **Run all agents is gone** (the owner did not want it). Each step's agent runs when the step is entered; a person decides each
  item (one approval row per item). **Approve all confident** stays, per step, and does not move the step on. The Back fix of
  7.13 stays (a rejection by `system` is no judgement). 7.13's tables and columns are left in place, unused; nothing was dropped.
- **Mapping runs before the glossary.** The MappingAgent maps only to elements that exist. A column no element fits is "Cannot
  map": **Ignore** (the existing excluded mapping: left out, not loaded) or **Request glossary element** (a glossary run for that
  column only; the glossary owner approves it; the approval makes the column's mapping proposal, by code, authored by the
  person who pressed Request, no model call). Mapping and the later steps go on with the mapped columns.
- **An ignored or requested column never blocks go-live.** The completion report, the feed page and the product page name them:
  "Left out, not loaded" and "waiting for glossary (not loaded yet)". After go-live the element's approval still makes the
  mapping proposal; once the steward approves it the configuration differs from the go-live's, so the owner approves a new
  go-live and the next released load adds the column to the product (7.19).
- **Known limit:** a requested column whose element is approved after the Transformations step gets no transformation or rule
  proposal from that session; the completion report shows "No rules yet" for it.
- Go-live, its test load and code version, and every load after it (steps 12-15), are as before.

## Roadmap (not built yet)

- **More exception fixes.** 7.14 proposes a transformation, a waiver or a referral; a rule change and a remap are not built.
- **Email for reports.** The report job tells people in the app; the email adapter is still a stub.
- **CI/CD pipeline.** Generated code and configuration promoted through environments by a pipeline, not by hand.
- **In-house data agents.** The agents run on the company's own model deployment (the Azure move), behind the same port.
