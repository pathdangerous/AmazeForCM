import { expect, test, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { BACKEND, CONSUMER, EXCEPTIONS, OPERATOR, REPO, RILEY, signIn, walk, type StepHooks } from "../operator_flow";

// Phase 7.42, T5: Bhupen's security master (fixtures/bbg) as one story in three tests, serial, each with its own page (and so
// its own video): 1 the operator onboards it and the first load is released; 2 the exception manager loads the next day's file,
// which drifts and is held, and works its exceptions to a released rerun; 3 the consumer finds the product and asks for a part of
// it. Mock provider (e2e/serve_api.py), one operator who holds every role (REQUIRE_FOUR_EYES=false), schema e2e_story.
//   cd e2e; npx playwright test -c playwright.bbg.config.ts
// The figures are counted from the fixtures, with the release threshold at 80 (playwright.bbg.config.ts; the product's is 90):
// 200 rows; the first load flags rows 32 (ISIN of 11 characters), 75 (CUSIP of 8), 122 and 156 (FIGI of 10 and 9) and the 23 rows
// with no ISIN, CUSIP or CINS (one_identifier): 27 rows, trust 86.5, released. The next day's file adds USd on 24 rows (rows 38, 54
// and 174 are also among the 23) and two copied PARSEKYABLE_DES (4 rows, row 180 is also among the 23): 51 rows, trust 74.5, held.
// After the USd waiver (21 rows waived: 38, 54 and 174 still fail one_identifier) the rerun flags 30 rows (4 + 4 + 23, less row 180): trust 85.0, released.

const BBG = `${REPO}fixtures/bbg/`;
const FILE = `${BBG}BBG_Security_master.xlsx`;
const V2 = `${BBG}BBG_Security_master_v2.xlsx`;
const FEED_CODE = "bbg_security_master";
const FEED_NAME = "Bloomberg security master";
const NEW_COLUMN = "ID_BB_GLOBAL_SHARE_CLASS_LEVEL";
const USD_RULE = "currency_price_currency_settle_crncy_all_usd";
const PYTHON = process.platform === "win32" ? ".venv\\Scripts\\python.exe" : ".runtime/python/cpython-3.14-linux-x86_64-gnu/bin/python3.14";

test.describe.configure({ mode: "serial" });

let feedId = ""; // the feed page of test 1, used by test 2

const cards = (page: Page) =>
  page.locator('[data-testid^="item-"]:not([data-testid^="item-badge"]):not([data-testid="item-decider"])');

// Approve every open card of the step, one at a time, each pinned by its id (the list may still be filling in)
async function approveAll(page: Page) {
  const open = cards(page).filter({ has: page.getByRole("button", { name: "Approve", exact: true }) });
  for (let i = 0; i < 100 && (await open.count()) > 0; i++) {
    const id = (await open.first().getAttribute("data-testid"))!;
    await page.getByTestId(id).getByRole("button", { name: "Approve", exact: true }).click();
    await expect(page.getByTestId(id).getByRole("button", { name: "Approve", exact: true })).toHaveCount(0, { timeout: 60_000 });
  }
}

// "Write the SQL myself": each rule is back-tested when it is added; the card says how many rows it flags on this file
const OWN_RULES = [
  { key: "br12_parsekyable_des", elements: "parsekyable_des, ticker, exch_code, asset_class", flags: "Flags nothing on this file",
    description: "BR-12 PARSEKYABLE_DES equals TICKER, EXCH_CODE and MARKET_SECTOR_DES joined by single spaces.",
    sql: "SELECT _row FROM curated WHERE parsekyable_des IS DISTINCT FROM concat_ws(' ', ticker, exch_code, asset_class)" },
  { key: "br08_isin_holds_cusip", elements: "isin, cusip", flags: "Flags 1 of 200 rows on this file", // row 75: the CUSIP of 8
    description: "BR-08 For ISINs starting US or CA, characters 3 to 11 equal the CUSIP.",
    sql: "SELECT _row FROM curated WHERE (isin LIKE 'US%' OR isin LIKE 'CA%') AND substr(isin, 3, 9) IS DISTINCT FROM cusip" },
  { key: "br11_exchange_codes", elements: "exch_code, exchange_mic, feed_source", flags: "Flags nothing on this file",
    description: "BR-11 UW requires XNAS, UN XNYS, UV OOTC, and FEED_SOURCE equals EXCH_CODE.",
    sql: "SELECT _row FROM curated WHERE (exch_code = 'UW' AND exchange_mic <> 'XNAS') OR (exch_code = 'UN' AND exchange_mic <> 'XNYS') "
       + "OR (exch_code = 'UV' AND exchange_mic <> 'OOTC') OR feed_source IS DISTINCT FROM exch_code" },
  { key: "br14_adr", elements: "instrument_type, security_typ2, country_iso", flags: "Flags nothing on this file",
    description: "BR-14 If SECURITY_TYP is ADR: SECURITY_TYP2 is Depositary Receipt and COUNTRY_ISO is not US.",
    sql: "SELECT _row FROM curated WHERE instrument_type = 'ADR' AND (security_typ2 IS DISTINCT FROM 'Depositary Receipt' OR country_iso = 'US')" },
];

const hooks: StepHooks = {
  // T1: the two repeated columns (each with the action to leave it out) and the three identifiers of an unusual length
  "step-profile": async (page) => {
    const issues = page.getByRole("table", { name: "Issues found in the file" });
    for (const column of ["ID_BB_COMPANY_2", "ID_MIC_PRIM_EXCH_2"]) {
      await expect(issues.getByRole("row").filter({ hasText: "Repeated column" }).filter({ hasText: column })).toHaveCount(1);
      await expect(cards(page).filter({ hasText: `${column} repeats` }).filter({ hasText: "better left out" })).toHaveCount(1);
    }
    const outliers = issues.getByRole("row").filter({ hasText: "Unusual length" });
    await expect(outliers).toHaveCount(3);
    await expect(outliers.filter({ hasText: "ID_ISIN" })).toContainText("except row 32");
    await expect(outliers.filter({ hasText: "ID_CUSIP" })).toContainText("except row 75");
    await expect(outliers.filter({ hasText: "ID_BB_GLOBAL" })).toContainText("except rows 122, 156");
    // 7.42c: the 23 rows with no ISIN, CUSIP or CINS (the rows 7.42b's rule flags on every load)
    const noCode = issues.getByRole("row").filter({ hasText: "No identifier" });
    await expect(noCode).toHaveCount(1);
    await expect(noCode).toContainText("ID_ISIN");
    await expect(noCode).toContainText("23");
  },
  // T2: the agent's rules are approved as they are (the identifier lengths flag the four bad rows); four of Bhupen's rules are
  // added as SQL and one is described in words. No ticker-length rule.
  "step-rules": async (page) => {
    await expect(cards(page).first()).toBeVisible({ timeout: 60_000 });
    await expect(cards(page).filter({ hasText: "figi_fixed_length" })).toContainText("Flags 2 of 200 rows on this file");
    await expect(cards(page).filter({ hasText: "isin_fixed_length" })).toContainText("Flags 1 of 200 rows on this file");
    await expect(cards(page).filter({ hasText: "cusip_fixed_length" })).toContainText("Flags 1 of 200 rows on this file");
    await expect(cards(page).filter({ hasText: /ticker_is_short|ticker.*length/ })).toHaveCount(0);
    // 7.42b: the rows with no ISIN, CUSIP or CINS; approveAll() approves it with the others
    await expect(cards(page).filter({ hasText: "one_identifier" })).toHaveCount(1);
    await expect(cards(page).filter({ hasText: "one_identifier" })).toContainText("Flags 23 of 200 rows on this file");
    await approveAll(page);
    await expect(cards(page).filter({ hasText: "one_identifier" }).filter({ hasText: "Pre-accepted" })).toHaveCount(1);
    for (const rule of OWN_RULES) {
      await page.getByRole("button", { name: "Add rule" }).click();
      const form = page.getByRole("group", { name: "Add rule" });
      await form.getByLabel("How", { exact: true }).selectOption("own");
      await form.getByLabel("Rule key", { exact: true }).fill(rule.key);
      await form.getByLabel("Description", { exact: true }).fill(rule.description);
      await form.getByLabel("SQL").fill(rule.sql);
      await form.getByLabel("Elements it checks").fill(rule.elements);
      await form.getByRole("button", { name: "Add item" }).click();
      const card = cards(page).filter({ hasText: "added by Olive Operator" }).filter({ hasText: rule.key });
      await expect(card).toHaveCount(1, { timeout: 60_000 });
      await expect(card).toContainText(rule.flags);
    }
    // BR-13 with Describe it: the agent's chips, code's SQL, a preview, then Add item
    await page.getByRole("button", { name: "Add rule" }).click();
    const form = page.getByRole("group", { name: "Add rule" });
    await form.getByLabel("Describe the rule").fill("currency, quote currency and settlement currency are all USD");
    await form.getByRole("button", { name: "Build rule" }).click();
    await expect(form.getByLabel("Rule key", { exact: true })).toHaveValue(USD_RULE, { timeout: 60_000 });
    await expect(form.getByRole("group", { name: /^Condition \d$/ })).toHaveCount(3);
    await expect(form.getByTestId("rule-query")).toContainText("USD", { timeout: 30_000 });
    await form.getByLabel("Description", { exact: true }).fill("BR-13 Currency, quote currency and settlement currency are all USD.");
    await form.getByRole("button", { name: "Preview affected rows" }).click();
    await expect(form.getByTestId("preview-counts")).toHaveText("Flags 0 of 200 rows", { timeout: 60_000 });
    await form.getByRole("button", { name: "Add item" }).click();
    await expect(cards(page).filter({ hasText: "added by Olive Operator" }).filter({ hasText: USD_RULE })).toHaveCount(1, { timeout: 60_000 });
    await approveAll(page); // the rules added by hand are proposals like any other: the operator approves them
  },
  // 7.31b: Riley and the provider's contact are the stakeholders
  "step-schedule": async (page) => {
    const step = page.getByTestId("schedule-step");
    await step.getByTestId("stakeholders-change").click();
    await step.getByTestId("stakeholder-user-dev-requester").check();
    await step.getByTestId("stakeholder-contact-Pat Provider").check();
    await step.getByTestId("stakeholders-save").click();
    await expect(step.getByTestId("stakeholders-note")).toHaveText("Saved as version 1.");
  },
  "step-go_live": async (page) => {
    const report = page.getByTestId("completion-report");
    await expect(report).toBeVisible();
    await expect(report).toContainText("added by hand");
  },
};

test("operator: the glossary file, the onboarding of version 1 and its first load released", async ({ page }) => {
  // the provider's contact, made before the onboarding: no app user, so nothing is delivered
  await page.goto(`${BACKEND}#/contacts`);
  await signIn(page, OPERATOR);
  await page.getByTestId("contact-add").click();
  await page.getByTestId("contact-name").fill("Pat Provider");
  await page.getByTestId("contact-email").fill("pat@vendor.example");
  await page.getByTestId("contact-organisation").fill("Bloomberg");
  await page.getByTestId("contact-side").selectOption("sender");
  await page.getByTestId("contact-save").click();
  await expect(page.getByTestId("contact-row-Pat Provider")).toContainText("none (recorded, not sent)");

  // T3: Bhupen's glossary as a glossary file. Every row is valid and owns its aliases; the owner approves every proposal
  await page.goto(`${BACKEND}#/glossary`);
  await page.getByTestId("glossary-file").setInputFiles(`${BBG}bbg_glossary_upload.csv`);
  await page.getByTestId("upload-glossary").click();
  await expect(page.getByTestId("glossary-upload-row")).toHaveCount(53, { timeout: 30_000 });
  await expect(page.locator('[data-testid="glossary-upload-row"][data-label="invalid"]')).toHaveCount(0);
  await expect(page.locator('[data-testid="glossary-upload-row"][data-label="alias_conflict"]')).toHaveCount(0);
  await expect(page.locator('[data-testid="glossary-upload-row"][data-label="duplicate_in_file"]')).toHaveCount(2);
  await page.getByLabel("Select all pending rows").check();
  const seen = page.getByTestId("impact-seen"); // an update of an element a product uses asks for the tick first
  if (await seen.isVisible({ timeout: 5_000 }).catch(() => false)) await seen.check();
  await page.getByTestId("approve-selected").click();
  await expect(page.getByTestId("glossary-import-result")).toContainText(/Approved \d+ · Rejected 0 · Refused 0/, { timeout: 60_000 });

  // the onboarding: recurring, business days at 07:00, 60 minutes' wait
  await page.goto(`${BACKEND}#/onboardings`);
  await page.getByTestId("onboard-a-file").click();
  await page.getByTestId("upload-file").setInputFiles(FILE);
  await page.getByTestId("upload-send").click();
  await expect(page.getByTestId("upload-preview")).toBeVisible({ timeout: 60_000 });
  const overlap = page.getByTestId("overlap-panel"); // a file like one already loaded is said, never blocked
  if (await overlap.isVisible()) await overlap.getByRole("button", { name: "Continue onboarding" }).click();
  await page.getByTestId("upload-feed-code").fill(FEED_CODE);
  await page.getByTestId("upload-feed-name").fill(FEED_NAME);
  await page.getByTestId("upload-schedule-kind-recurring").check();
  await page.getByTestId("upload-schedule-frequency").selectOption("business_days");
  await page.getByTestId("upload-schedule-time").fill("07:00");
  await page.getByTestId("upload-schedule-grace").fill("60");
  await page.getByTestId("upload-confirm").click();
  await expect(page).toHaveURL(/#\/onboarding\//, { timeout: 60_000 });
  await walk(page, undefined, hooks);

  // the feed page: the first load is released at trust 86.5 (threshold 80), rows 32, 75, 122 and 156 and the 23 with no identifier flagged
  await page.goto(`${BACKEND}#/feeds`);
  await page.getByTestId(`feed-link-${FEED_CODE}`).click();
  await expect(page).toHaveURL(/#\/feed\//);
  feedId = page.url().split("/feed/")[1];
  const certification = page.getByTestId("section-loads").getByTestId("certification").first();
  await expect(certification).toContainText("trust 86.5 (threshold 80.0): released", { timeout: 60_000 });
  await expect(certification).toContainText("27 of 200 rows flagged");
  await expect(page.getByTestId("section-code").getByTestId("code-meta")).toContainText("Version 1, approved by");
  // 7.23: Riley is a consumer of the product (the owner granted access), so a change to it reaches Riley's bell
  expect(execFileSync(PYTHON, ["-m", "e2e.demo_consumer", FEED_CODE], { cwd: REPO, encoding: "utf-8" })).toContain("granted dev-requester");
});

test("exception manager: version 2 drifts, is held, and its exceptions are worked to a released rerun", async ({ page }) => {
  expect(feedId).not.toBe("");
  // Olive stores the next day's file; Load now is operations' job, so Eden presses it
  await page.goto(`${BACKEND}#/feed/${feedId}`);
  await signIn(page, OPERATOR);
  await page.getByTestId("reupload-file").setInputFiles(V2);
  await expect(page.getByText("Operations presses Load now to load it.")).toBeVisible({ timeout: 30_000 });
  await signIn(page, EXCEPTIONS);
  await page.getByTestId("load-now").click();
  const drift = page.getByTestId("drift");
  await expect(drift.getByTestId("drift-report")).toContainText(`New columns: ${NEW_COLUMN}`, { timeout: 60_000 });

  // the drift is the owner's: the new column (informational) and MARKET_SECTOR's type change (breaking: the impact tick first)
  await signIn(page, OPERATOR);
  const newColumn = drift.getByTestId("drift-actions").locator("li").filter({ hasText: "map new column" });
  await newColumn.getByRole("button", { name: "Select" }).click();
  await expect(newColumn).toContainText("selected");
  await expect(drift.getByTestId("drift-report")).toContainText("MARKET_SECTOR");
  const typeChange = drift.getByTestId("drift-actions").locator("li").filter({ hasText: "accept type change" });
  const impact = typeChange.getByTestId("impact-panel");
  await expect(impact).toBeVisible({ timeout: 30_000 });
  await expect(impact).toContainText("MARKET_SECTOR");
  const accept = typeChange.getByRole("button", { name: "Select" });
  if (await typeChange.getByTestId("impact-seen").isVisible()) await typeChange.getByTestId("impact-seen").check();
  await accept.click();
  await expect(typeChange).toContainText("selected");

  // the glossary builder drafted an element for the new column: the owner approves it, the steward maps it
  await page.goto(`${BACKEND}#/glossary`);
  const element = page.locator(`[data-testid="glossary-proposal"][data-column="${NEW_COLUMN}"]`);
  await expect(element).toBeVisible({ timeout: 90_000 });
  await element.getByRole("radio").first().check();
  await element.getByTestId("approve").click();
  await expect(page.getByTestId("glossary-decided")).toBeVisible();
  // the type change reaches the code through the glossary: market_sector was an integer (the code 2) and is now the text
  // "Equity", so the owner uploads its new version as text; without it every value of v2 fails its cast and the file is held
  await page.getByTestId("glossary-file").setInputFiles({ name: "market_sector.csv", mimeType: "text/csv", buffer: Buffer.from(
    "key,name,domain,data_type,definition,aliases\r\nmarket_sector,MARKET_SECTOR,security_master,string,"
    + "\"The Bloomberg market sector, as given by the source: a numeric code until 2026-12-16, then its text (Equity).\",\r\n") });
  await page.getByTestId("upload-glossary").click();
  await expect(page.locator('[data-testid="glossary-upload-row"][data-label="update"]')).toHaveCount(1, { timeout: 30_000 });
  await expect(page.locator('[data-testid="glossary-upload-row"][data-label="update"]')).toContainText("changes data_type");
  await page.getByLabel("Select all pending rows").check();
  const impactOfUpdate = page.getByRole("region", { name: "Impact of this change" }); // breaking: Riley's product has it
  await expect(impactOfUpdate).toContainText("Breaking", { timeout: 30_000 });
  await expect(impactOfUpdate).toContainText("Riley Requester");
  await expect(page.getByTestId("approve-selected")).toBeDisabled();
  await impactOfUpdate.getByTestId("impact-seen").check();
  await page.getByTestId("approve-selected").click();
  await expect(page.getByTestId("glossary-import-result")).toContainText("Approved 1 · Rejected 0 · Refused 0", { timeout: 60_000 });
  await page.goto(`${BACKEND}#/feed/${feedId}`);
  await page.getByTestId("propose-mappings").click();
  const mapping = page.locator(`[data-testid="mapping-row"][data-column="${NEW_COLUMN}"]`);
  await expect(mapping.getByTestId("pending-mapping")).toBeVisible({ timeout: 60_000 });
  await mapping.getByRole("radio").first().check();
  await mapping.getByTestId("approve-mapping").click();
  await expect(mapping.getByTestId("pending-mapping")).toBeHidden({ timeout: 60_000 });

  // a new go-live, after a passed pipeline run
  await page.getByTestId("prepare-go-live").click();
  await expect(page.getByTestId("go-live-summary")).toBeVisible({ timeout: 120_000 });
  await page.getByTestId("go-live-summary").getByRole("button", { name: "Run pipeline" }).click();
  await expect(page.getByTestId("go-live-summary").getByTestId("pipeline-panel")).toContainText("Latest result: Passed", { timeout: 120_000 });
  await page.getByTestId("approve-go-live").click();
  await expect(page.getByTestId("go-live-latest")).toContainText("2", { timeout: 60_000 });

  // the first Load now of v2 failed its cast (MARKET_SECTOR's "Equity" under code version 1); Eden loads the stored file again
  // under code version 2: it is held, its trust below 80
  await signIn(page, EXCEPTIONS);
  await page.reload();
  await page.getByTestId("load-now").click();
  const latest = page.getByTestId("section-loads").getByTestId("certification").first();
  await expect(latest).toContainText("trust 74.5 (threshold 80.0): held", { timeout: 120_000 });
  // 24 USd, 2 copied PARSEKYABLE_DES (4 rows), the 4 of v1 and the 23 with no identifier, less 4 rows two rules flag (38, 54, 174, 180)
  await expect(latest).toContainText("51 of 200 rows flagged");

  // version 2 is held: Monitoring shows the feed red
  await page.goto(`${BACKEND}#/monitoring`);
  const watched = page.getByTestId(`monitoring-row-${FEED_CODE}`);
  await expect(watched.getByTestId("severity")).toContainText("Red", { timeout: 60_000 });
  await expect(watched).toContainText("Latest load held");

  // the Exception manager, filtered to the feed and its held load: the USd group, the copied PARSEKYABLE_DES, the identifier
  // lengths and the 23 rows with no identifier
  const loadOptions = page.getByLabel("Load", { exact: true }).locator("option");
  async function openManager() {
    await page.goto(`${BACKEND}#/exceptions`);
    await page.getByLabel("Feed", { exact: true }).selectOption({ label: FEED_CODE });
    await expect.poll(() => loadOptions.count(), { timeout: 30_000 }).toBeGreaterThan(1);
    await page.getByLabel("Load", { exact: true }).selectOption((await loadOptions.last().getAttribute("value"))!);
  }
  await openManager();
  const manager = page.getByTestId("manager-table");
  const usd = manager.locator("tbody tr").filter({ hasText: USD_RULE });
  await expect(usd).toHaveCount(1, { timeout: 30_000 });
  await expect(usd).toContainText("A | Aa | A");
  await expect(usd).toContainText("24");
  await expect(manager.locator("tbody tr").filter({ hasText: "one_row_per_parsekyable_des" })).toHaveCount(1);
  await expect(manager.locator("tbody tr").filter({ hasText: "figi_fixed_length" })).toHaveCount(1);
  await expect(manager.locator("tbody tr").filter({ hasText: "one_identifier" })).toHaveCount(1);
  await expect(manager.locator("tbody tr").filter({ hasText: "one_identifier" })).toContainText("23");

  // a defect from the USd group: the agent drafts it, the person raises it
  await usd.click();
  const groupDetail = page.getByTestId("manager-detail");
  await groupDetail.getByRole("button", { name: "Raise defect", exact: true }).click();
  const raiseDialog = page.getByRole("dialog", { name: "Raise defect", exact: true });
  await raiseDialog.getByRole("button", { name: "Draft with the agent" }).click();
  await expect(raiseDialog.getByLabel("Title")).toHaveValue(new RegExp(`${USD_RULE} flags 24 rows of `), { timeout: 60_000 });
  await raiseDialog.getByRole("button", { name: "Raise", exact: true }).click();
  const raisedNote = raiseDialog.getByRole("status").filter({ hasText: "Raised DEF-" });
  await expect(raisedNote).toBeVisible({ timeout: 30_000 });
  const defectId = ((await raisedNote.locator("a").getAttribute("href")) ?? "").replace("#/defects/", "");
  await page.keyboard.press("Escape");

  // Propose fixes: the USd group is waived (cents, a real quote unit), the other groups referred to the provider
  await openManager();
  await expect(manager.locator("tbody tr").first()).toBeVisible({ timeout: 30_000 });
  const all = page.getByLabel("Select all groups on this page");
  await all.check();
  await page.getByRole("button", { name: "Propose fixes" }).click();
  await expect(page.getByTestId("manager-results")).toContainText("Nothing changes until people decide them", { timeout: 60_000 });
  const figi = manager.locator("tbody tr").filter({ hasText: "figi_fixed_length" });
  await expect(usd).toContainText("fix proposed", { timeout: 30_000 }); // the list is read again after the proposals
  await expect(figi).toContainText("fix proposed");
  const noIdentifier = manager.locator("tbody tr").filter({ hasText: "one_identifier" });
  await expect(noIdentifier).toContainText("fix proposed");
  await usd.click();
  await expect(groupDetail).toContainText("Waive:");
  await page.keyboard.press("Escape");
  await figi.click();
  await expect(groupDetail).toContainText("Refer to the provider:");
  await page.keyboard.press("Escape");
  await noIdentifier.click(); // the provider must send an identifier for these rows: referred, like the lengths
  await expect(groupDetail).toContainText("Refer to the provider:");
  await page.keyboard.press("Escape");
  await all.check();
  await page.getByRole("button", { name: "Approve selected fixes" }).click(); // Eden: the exception manager
  await expect(page.getByTestId("manager-results")).toContainText("approved", { timeout: 60_000 });
  await signIn(page, OPERATOR); // the waiver waits for the feed's owner, Olive
  await openManager();
  await page.getByTestId("chip-status-waiting_owner").click();
  await expect(manager.locator("tbody tr").filter({ hasText: USD_RULE })).toHaveCount(1, { timeout: 30_000 });
  await all.check();
  await page.getByRole("button", { name: "Approve selected fixes" }).click();
  await expect(page.getByTestId("manager-results")).toContainText("approved", { timeout: 60_000 });

  // Eden reruns the held load: released
  await signIn(page, EXCEPTIONS);
  await openManager();
  await page.getByTestId("chip-status-resolved").click();
  await expect(manager).toContainText("resolved", { timeout: 30_000 });
  await all.check();
  await page.getByLabel("Reason for the rerun").fill("The USd waiver is approved.");
  await page.getByRole("button", { name: "Rerun held load" }).click();
  await expect(page.getByTestId("manager-results")).toContainText( // 30 of 200 flagged: the 4 of v1, the 4 rows of the copied PARSEKYABLE_DES and the 23 with no identifier, less row 180
    // 21 rows waived, not 24: a waived row has no flag left, and rows 38, 54 and 174 (USd) still fail one_identifier
    "Rerun released: trust 85.0 (it was 74.5); 21 rows waived", { timeout: 120_000 });
  await page.goto(`${BACKEND}#/monitoring`);
  await expect(async () => {
    const red = /Red/.test(await watched.getByTestId("severity").innerText());
    expect(!red || /Delivery missing/.test((await watched.textContent()) ?? "")).toBe(true);
  }).toPass({ timeout: 30_000 });
  await expect(watched).not.toContainText("Latest load held");

  // the defect: assigned, worked, fixed; the rerun passed its rule, so it is verified and closed
  await page.goto(`${BACKEND}#/defects/${defectId}`);
  const defectPage = page.getByTestId("defect-detail");
  await defectPage.getByLabel("Assign to").selectOption({ label: "Olive Operator" });
  await defectPage.getByRole("button", { name: "Assign", exact: true }).click();
  await expect(defectPage.getByTestId("status-assigned")).toBeVisible({ timeout: 30_000 });
  await defectPage.getByRole("button", { name: "Start work" }).click();
  await expect(defectPage.getByTestId("status-in_progress")).toBeVisible({ timeout: 30_000 });
  await defectPage.getByRole("button", { name: "Mark fixed" }).click();
  const passed = page.getByTestId("next-load-passed");
  await expect(passed).toContainText(`${USD_RULE} flagged no row in it`, { timeout: 30_000 });
  await passed.getByRole("button", { name: "Mark verified" }).click();
  await expect(defectPage.getByTestId("status-verified")).toBeVisible({ timeout: 30_000 });
  await defectPage.getByRole("button", { name: "Close", exact: true }).click();
  await expect(defectPage.getByTestId("status-closed")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("defect-timeline")).toContainText("assigned it to Olive Operator");

  // the audit view: the waiver and the rerun are there
  await page.goto(`${BACKEND}#/audit`);
  const audit = page.getByTestId("audit");
  await expect(audit.getByTestId("audit-row").first()).toBeVisible({ timeout: 30_000 });
  await expect(audit.getByTestId("audit-row").filter({ hasText: "rerun of load" })).toHaveCount(1);
  await expect(audit.getByTestId("audit-row").filter({ hasText: "(waiver)" }).first()).toBeVisible();
});

test("consumer: the product, its whole table, and a part of it asked for in words", async ({ page }) => {
  await page.goto(`${CONSUMER}#/catalogue`);
  await signIn(page, RILEY);
  await page.getByTestId(`catalogue-product-${FEED_CODE}`).click();
  await expect(page.getByTestId("get-data")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByTestId("product-trust")).toContainText(/\d+ of 200 rows flagged · certified/);
  await expect(page.getByRole("list", { name: "Data lineage" })).toBeVisible();
  await page.getByTestId("whole-show").click();
  await expect(page.getByTestId("result-count")).toContainText("200 rows match", { timeout: 60_000 });

  // the assistant maps the sector and the exchange, and says what it could not map: there is no market cap in the product
  await page.getByTestId("get-mode-part").check();
  await page.getByLabel("Describe the part you need").fill(
    "Information Technology companies on NASDAQ: ticker, name, ISIN and GICS industry, with a market cap above 100 billion");
  await page.getByTestId("query-build").click();
  await expect(page.getByTestId("query-notes")).toContainText('Could not map: "a market cap above 100 billion"', { timeout: 60_000 });
  const filters = page.getByTestId("chips-filters");
  await expect(filters.getByRole("button", { name: /^Edit filter/ })).toHaveCount(2);
  await expect(filters.getByRole("button", { name: /^Edit filter .* = Information Technology$/ })).toBeVisible();
  await page.getByTestId("query-show").click();
  await expect(page.getByTestId("result-count")).toContainText("27 rows match of 200 in the table", { timeout: 60_000 });

  // the exchange chip edited to New York: 12 rows
  await filters.getByRole("button", { name: /^Edit filter .* = NASDAQ GS$/ }).click();
  await page.getByLabel("Filter value").fill("New York");
  await page.getByRole("button", { name: "Apply filter" }).click();
  await page.getByTestId("query-show").click();
  await expect(page.getByTestId("result-count")).toContainText("12 rows match of 200 in the table", { timeout: 60_000 });
  const [csv] = await Promise.all([page.waitForEvent("download"), page.getByTestId("result-csv").click()]);
  expect(readFileSync(await csv.path(), "utf-8").trim().split(/\r?\n/)).toHaveLength(13); // the header and 12 rows

  // saved, and run again from My saved queries
  await page.getByTestId("result-save").click();
  await page.getByTestId("save-name").fill("IT on the NYSE");
  await page.getByTestId("save-confirm").click();
  await expect(page.getByTestId("save-done")).toContainText('Saved as "IT on the NYSE".');
  await page.getByRole("link", { name: "My saved queries" }).first().click();
  await expect(page.getByTestId("saved-list")).toContainText("IT on the NYSE");
  await page.getByTestId("saved-run").click();
  await expect(page.getByTestId("result-saved")).toHaveText('Result of "IT on the NYSE", version 1', { timeout: 60_000 });
  await expect(page.getByTestId("result-count")).toContainText("12 rows match of 200 in the table");

  // Riley's bell: the type change of MARKET_SECTOR, and the day version 2 was held
  await page.goto(`${CONSUMER}#/notifications`);
  const notices = page.getByTestId("notifications");
  await expect(notices).toContainText(/MARKET_SECTOR in .* changed type/, { timeout: 30_000 });
  await expect(notices).toContainText(/was not refreshed today/);
});
