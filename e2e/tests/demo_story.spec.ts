import { expect, test, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { BACKEND, CONSUMER, EXCEPTIONS, FEED_CODE, FILE, OPERATOR, REPO, RILEY, signIn, upload, walk, type StepHooks } from "../operator_flow";

// The demo (docs/demo.md), as one story. Phase 7.22: version 1 is onboarded step by step (no Run all agents), with
// Approve all confident on the glossary step. Phase 7.12, as before: upload version 1, profile and actions, a rule added
// by hand, one agent rule edited and one rejected (T7), the completion report, code version 1, approve and release; then
// version 2 (a new column and two columns swapped): drift, its actions, the update, code version 2 and the diff, and the
// overview. Mock provider, one operator who holds every role (REQUIRE_FOUR_EYES=false), schema e2e_story.
//   cd e2e; npx playwright test -c playwright.demo.config.ts
// Every step is a click on a screen: the update after "Load now" on version 2 uses the Glossary tab (the element), the feed
// page's Mapping section (the mapping) and its Go live section (prepare and approve), as the operator.

const V2 = `${REPO}fixtures/sources/Synthetic_Security_Master_v2.xlsx`;
const PYTHON = process.platform === "win32" ? ".venv\\Scripts\\python.exe" : ".runtime/python/cpython-3.14-linux-x86_64-gnu/bin/python3.14";

async function reject(page: Page, card: ReturnType<Page["locator"]>, why: string) {
  await card.getByRole("button", { name: "Reject", exact: true }).click();
  await card.getByLabel("Why it is rejected").fill(why);
  await card.getByRole("button", { name: "Confirm", exact: true }).click();
}

const hooks: StepHooks = {
  // 7.31c: Mapping shows the matched columns only, with one line for the others
  "step-mapping": async (page) => {
    await expect(page.getByText(/with no glossary match go(es)? to Glossary requests\./)).toBeVisible();
    await expect(page.getByTestId("cannot-map")).toHaveCount(0);
    // 7.37a (owner's decision): TICKER_NAME fits both ticker and the Bloomberg element name, so the steward chooses; the
    // story picks ticker, which the rule added by hand at Rules checks (the walk would take the first option, name)
    const choice = page.getByLabel("Choice for TICKER_NAME");
    const card = page.locator('[data-testid^="item-"]').filter({ has: choice });
    await choice.selectOption({ label: "ticker" });
    await card.getByRole("button", { name: "Approve", exact: true }).click();
    await expect(card.getByRole("button", { name: "Approve", exact: true })).toHaveCount(0, { timeout: 60_000 });
  },
  // the Glossary requests step: columns no element fits are listed in words, and Approve & next waits until each has a
  // choice. The walk ignores one and requests the rest (operator_flow.ts), so the later drift and exceptions have their
  // columns mapped
  "step-glossary": async (page) => {
    const list = page.getByTestId("cannot-map");
    await expect(list).toContainText("Cannot map: no glossary element fits");
    await expect(list).toContainText("Undecided");
    await expect(page.getByTestId("workspace-approve")).toBeDisabled();
  },
  // the builder drafted an element for each requested column and for no other
  "step-glossary-drafted": async (page) => {
    await expect(page.getByTestId("workspace-approve-confident")).toBeVisible();
    const items = page.locator('[data-testid^="item-"]:not([data-testid^="item-badge"]):not([data-testid="item-decider"])');
    await expect(items.first()).toBeVisible({ timeout: 60_000 });
    await expect(page.getByTestId("workspace-preaccepted")).toBeVisible();
  },
  // T1: the facts in plain words, each action says who does it; a person adds one and rejects one
  "step-profile": async (page) => {
    await expect(page.getByTestId("profile-plain")).toBeVisible();
    await expect(page.getByTestId("action-who").first()).toBeVisible();
    await page.getByRole("button", { name: "Add action" }).click();
    const form = page.getByRole("group", { name: "Add action" });
    await form.getByLabel("Action", { exact: true }).selectOption("add_rule");
    await form.getByLabel("Column", { exact: true }).selectOption("SECTOR");
    await form.getByLabel("Why", { exact: true }).fill("A sector must never be empty.");
    await form.getByRole("button", { name: "Add item" }).click();
    await expect(page.getByText("added by Olive Operator").first()).toBeVisible();
    const policy = page.locator('[data-testid^="item-"]:not([data-testid^="item-badge"])').filter({ hasText: "Decide what happens" }).first();
    await reject(page, policy, "The default policy is enough for the demo.");
  },
  // T7: add one rule by hand (back-tested), edit one agent rule, reject one
  "step-rules": async (page) => {
    // 7.20: click a rule: its rows open in a panel with the failing count; Escape closes it and the focus returns
    const opener = page.getByRole("button", { name: /^Show rows of / }).first();
    await opener.focus();
    await opener.click();
    const rows = page.getByRole("dialog").getByTestId("rule-rows");
    await expect(rows.getByTestId("rule-rows-counts")).toContainText(/\d+ of \d+ rows fail/, { timeout: 60_000 });
    await expect(rows.locator("td[data-state]").first()).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toBeHidden();
    await expect(opener).toBeFocused();
    const cards = page.locator('[data-testid^="item-"]:not([data-testid^="item-badge"]):not([data-testid="item-decider"])');
    await page.getByRole("button", { name: "Add rule" }).click();
    const form = page.getByRole("group", { name: "Add rule" });
    if ((await form.getByLabel("How", { exact: true }).count()) > 0) await form.getByLabel("How", { exact: true }).selectOption("own");
    await form.getByLabel("Rule key", { exact: true }).fill("demo_ticker_is_short");
    await form.getByLabel("Description", { exact: true }).fill("A ticker is shorter than 60 characters.");
    await form.getByLabel("SQL").fill('SELECT _row FROM curated WHERE length("ticker") > 60');
    await form.getByLabel("Elements it checks").fill("ticker");
    await form.getByRole("button", { name: "Add item" }).click();
    await expect(cards.filter({ hasText: "added by Olive Operator" }).filter({ hasText: "demo_ticker_is_short" })).toHaveCount(1,
      { timeout: 60_000 });
    const agents = cards.filter({ hasNotText: "added by" }).filter({ has: page.getByRole("button", { name: "Edit", exact: true }) });
    const edit = agents.first();
    await edit.getByRole("button", { name: "Edit", exact: true }).click();
    await page.getByLabel("Description").first().fill("Reworded by the operator.");
    await page.getByRole("button", { name: "Save edit" }).click();
    await expect(cards.filter({ hasText: "edited by" })).not.toHaveCount(0, { timeout: 60_000 });
    const other = cards.filter({ hasNotText: "added by" }).filter({ hasNotText: "edited by" })
      .filter({ has: page.getByRole("button", { name: "Reject", exact: true }) }).first();
    const id = await other.getAttribute("data-testid"); // the card stops matching once Reject is pressed: pin it by id
    await reject(page, page.getByTestId(id!), "Not needed for the demo.");
  },
  // 7.31b: Schedule & SLA, in one place during onboarding. Riley and the provider's contact are stakeholders; the SLA's exceptions over tolerance
  // event pages Eden on our side and records a message for the provider's contact (no email leaves Amaze)
  "step-schedule": async (page) => {
    const step = page.getByTestId("schedule-step");
    await expect(step.getByTestId("schedule-step-not-set")).toHaveText(
      "Not set yet: SLA, Load dependencies, File-name pattern, Stakeholders. Only the schedule is needed to go on.");
    await step.getByTestId("stakeholders-change").click();
    await step.getByTestId("stakeholder-user-dev-requester").check();
    await step.getByTestId("stakeholder-contact-Pat Provider").check();
    await step.getByTestId("stakeholders-save").click();
    await expect(step.getByTestId("stakeholders-note")).toHaveText("Saved as version 1.");
    await step.getByTestId("sla-change").click();
    const pick = async (id: string, name: string) => {
      await step.getByTestId(id).click();
      await page.getByRole("option", { name, exact: true }).click();
    };
    await pick("sla-event", "Exceptions over tolerance");
    await pick("exceptions_over_tolerance-0-team", "IT Operations L1");
    await step.getByTestId("exceptions_over_tolerance-add").click();
    await pick("exceptions_over_tolerance-1-side", "Provider side");
    await pick("exceptions_over_tolerance-1-team", "Provider Support");
    await step.getByTestId("sla-save").click();
    await expect(step.getByTestId("sla-current-exceptions_over_tolerance")).toContainText("Provider Support");
    await expect(step.getByTestId("schedule-step-not-set")).toHaveText(
      "Not set yet: Load dependencies, File-name pattern. Only the schedule is needed to go on.");
  },
  // T2: the completion report before go-live
  "step-go_live": async (page) => {
    const report = page.getByTestId("completion-report");
    await expect(report).toBeVisible();
    // 7.22: a mapped column names its element as a link; hover or focus shows the definition, data type and aliases
    const element = report.getByRole("list", { name: "Mapped columns" }).getByRole("link").first();
    await element.hover();
    await expect(page.getByRole("tooltip")).toContainText("Type:");
    await page.keyboard.press("Escape");
    await element.focus();
    await expect(page.getByRole("tooltip")).toContainText("Type:");
    await expect(report).toContainText("Left out (not loaded)");
    await expect(report).toContainText("added by hand");
    await expect(report).toContainText("Items:");
  },
};

test("the demo: version 1 to released, then version 2 with drift, code version 2 and its diff", async ({ page, browser }) => {
  // 7.31b: the provider's contact, made on Govern -> Contacts before the onboarding; no app user, so nothing is delivered
  await page.goto(`${BACKEND}#/contacts`);
  await signIn(page, OPERATOR);
  await page.getByTestId("contact-add").click();
  await page.getByTestId("contact-name").fill("Pat Provider");
  await page.getByTestId("contact-email").fill("pat@vendor.example");
  await page.getByTestId("contact-organisation").fill("Synthetic Vendor");
  await page.getByTestId("contact-side").selectOption("sender");
  await page.getByTestId("contact-save").click();
  await expect(page.getByTestId("contact-row-Pat Provider")).toContainText("none (recorded, not sent)");

  await upload(page);
  await expect(page.getByText("Run all agents")).toHaveCount(0); // 7.22: removed
  await walk(page, undefined, hooks);

  // the feed page: code version 1 (T3)
  await page.goto(`${BACKEND}#/feeds`);
  await page.getByTestId(`feed-link-${FEED_CODE}`).click();
  // 7.31b, T4: at go-live each stakeholder got the summary; the provider's contact is recorded, not sent
  const sent = page.getByTestId("stakeholders-sent");
  await expect(sent).toContainText("Onboarding summary to Pat Provider, external, not sent (pat@vendor.example)", { timeout: 30_000 });
  await expect(sent).toContainText("Onboarding summary to Riley Requester, in the app");
  const code = page.getByTestId("section-code");
  await expect(code.getByTestId("code-meta")).toContainText("Version 1, approved by dev-operator", { timeout: 30_000 });
  // 7.17: the run the owner needed before approving is listed under the version it became, with its stages and commit hash
  const run1 = code.getByTestId("pipeline-run").first();
  await expect(run1).toContainText("Passed", { timeout: 30_000 });
  await expect(run1).toContainText("test load: passed");
  const commit1 = await run1.locator("code").first().textContent();
  expect(commit1).toMatch(/^[0-9a-f]{10}$/);
  await expect(code.getByRole("button", { name: "curated.sql" })).toBeVisible();
  const feedId = page.url().split("/feed/")[1];

  // 7.16: the history of the last 21 days, made by the real daily pipeline (python -m core.seed --demo-history, here on the
  // story's database, committed while the API runs). After the first load, before version 2: waivers approved later apply
  // to every later scheduled load, so the Monday failures must be there first.
  const seeded = execFileSync(PYTHON, ["-m", "e2e.demo_history"], { cwd: REPO, encoding: "utf-8" });
  expect(seeded).toContain("demo history: 20 days loaded"); // 7.21: one weekday the source did not answer
  expect(seeded).toContain("2 came late, 1 day with no delivery");

  // 7.23: Riley is a consumer of the product (the owner granted access), so a change that touches it reaches Riley's bell.
  // The grant is an append-only event, recorded through the repository like the history above.
  expect(execFileSync(PYTHON, ["-m", "e2e.demo_consumer", FEED_CODE], { cwd: REPO, encoding: "utf-8" })).toContain("granted dev-requester");

  // 7.21: the Deliveries tab of the feed, answered at Create the feed as "Recurring, business days, 07:00, 60 min wait period".
  // The files came at 07:20 (on time), one weekday nothing came (missing), two came at 10:30 (late), and the weekend files
  // are "unexpected": nothing is due on a weekend.
  await page.getByTestId("feed-tab-deliveries").click();
  const deliveries = page.getByTestId("deliveries-tab");
  await expect(deliveries.getByTestId("dlv-schedule")).toHaveText("Recurring, on business days at 07:00 UTC, 60 min wait period",
                                                                  { timeout: 30_000 });
  // Today's own first load (made when the story runs) may also be late or unexpected, so the seeded days are found by their words.
  // The seeded missing day is one; today's own slot is a second one when the story runs after 19:00 UTC on a weekday: a load
  // received after the half-way point between two due times counts for the next delivery (the matching rule of
  // core/steps/deliveries.py), so today's 07:00 is then missing. Either way the seeded day is there.
  await expect(deliveries.getByTestId("dlv-missing")).toContainText(/[12]/);
  expect(await deliveries.locator('[data-testid="dlv-cell"][data-status="missing"]').count()).toBeGreaterThanOrEqual(1);
  expect(await deliveries.locator('[data-testid="dlv-cell"][data-status="missing"]').count()).toBeLessThanOrEqual(2);
  await expect(deliveries.locator('[data-testid="dlv-cell"][data-status="late"]').filter({ hasText: "Late 150 min" })).toHaveCount(2);
  await expect(deliveries.locator('[data-testid="dlv-cell"][data-status="missing"]').first()).toContainText("Missing"); // words, not colour
  await expect(deliveries.getByTestId("dlv-unexpected")).toBeVisible();
  await expect(deliveries.getByTestId("dlv-arrival-chart")).toBeVisible();
  await expect(deliveries.getByTestId("dlv-rows-chart")).toBeVisible();
  await page.getByTestId("feed-tab-overview").click();
  await expect(page.getByTestId("deliveries-tab")).toHaveCount(0);

  // 7.16: a profile nothing points to. "Profile again" runs step 02 on the latest file as a new version and writes no sign-off
  // (only a file with the feed's current columns is taken); twice makes profile 2 and 3. Profile 1 is the registered one and
  // profile 3 the latest: both stay. Erase the profiles older than 3: profile 2 goes, with a reason, after a confirm.
  await page.goto(`${BACKEND}#/feed/${feedId}`);
  const again = page.getByTestId("profile-history");
  await expect(again).toBeVisible({ timeout: 30_000 });
  for (const version of [2, 3]) {
    await again.getByRole("button", { name: "Profile again" }).click();
    await expect(again.getByTestId(`history-profile-${version}`)).toBeVisible({ timeout: 60_000 });
  }
  await expect(again.getByTestId("erase-preview")).toContainText("Would erase: Profile 2.");
  await expect(again.getByTestId("erase-preview")).toContainText("Kept: Profile 1 (its registration)");
  await again.getByLabel("Why it is erased").fill("Profiled twice to show the erase.");
  await again.getByRole("button", { name: "Erase", exact: true }).click();
  await again.getByRole("button", { name: "Confirm erase" }).click();
  await expect(again.getByTestId("history-profile-2")).toContainText("erased by", { timeout: 30_000 });
  await expect(again.getByTestId("history-profile-2")).toContainText("Profiled twice to show the erase.");
  await expect(again.getByTestId("history-profile-3")).toContainText("kept: it is the latest");

  // version 2: store the file, then Load now
  // 7.26: Olive (backend team) stores the new file; Load now is operations' job, so Eden (Exceptions) presses it; Olive goes
  // on with the drift it finds
  await page.getByTestId("reupload-file").setInputFiles(V2);
  await expect(page.getByText("Operations presses Load now to load it.")).toBeVisible({ timeout: 30_000 });
  await signIn(page, EXCEPTIONS);
  await page.getByTestId("load-now").click();
  const drift = page.getByTestId("drift");
  await expect(drift.getByTestId("drift-report")).toContainText("New columns: BEST_FCF", { timeout: 60_000 });
  await signIn(page, OPERATOR);
  await expect(drift.getByTestId("drift-report")).toContainText("information only");
  const newColumn = drift.getByTestId("drift-actions").locator("li").filter({ hasText: "map new column" });
  await expect(newColumn).toContainText("Agent applies, proposed by rules");
  await newColumn.getByRole("button", { name: "Select" }).click();
  await expect(newColumn).toContainText("selected");

  // the type change and the rule that flags more rows are in the report too, each with its action
  await expect(drift.getByTestId("drift-report")).toContainText("BEST_DPS DOUBLE to VARCHAR");
  await expect(drift.getByTestId("drift-report")).toContainText("best_sales_not_negative");
  const typeChange = drift.getByTestId("drift-actions").locator("li").filter({ hasText: "accept type change" });
  await expect(typeChange).toBeVisible();
  await expect(drift.getByTestId("drift-actions").locator("li").filter({ hasText: "review rule" })).toBeVisible();

  // 7.23: before the type change is accepted the Impact panel says what depends on BEST_DPS. It is breaking for the product
  // Riley has, so Select waits for "I have seen the impact"; the new column above was informational and needed no tick.
  const impact = typeChange.getByTestId("impact-panel");
  await expect(impact).toBeVisible({ timeout: 30_000 });
  await expect(impact).toHaveAttribute("data-severity", "breaking");
  await expect(impact).toContainText("Breaking"); // the word, not only the fill
  await expect(impact).toContainText("BEST_DPS");
  await expect(impact).toContainText("Riley Requester");
  const accept = typeChange.getByRole("button", { name: "Select" });
  await expect(accept).toBeDisabled();
  await typeChange.getByTestId("impact-seen").check();
  await expect(accept).toBeEnabled();
  await accept.click();
  await expect(typeChange).toContainText("selected");

  // the update, all on screen: the glossary owner approves BEST_FCF's element (Glossary tab) ...
  await page.goto(`${BACKEND}#/glossary`);
  const element = page.locator('[data-testid="glossary-proposal"][data-column="BEST_FCF"]');
  await expect(element).toBeVisible({ timeout: 90_000 }); // the glossary builder runs in the background
  await element.getByRole("radio").first().check();
  await element.getByTestId("approve").click();
  await expect(page.getByTestId("glossary-decided")).toBeVisible();

  // ... the steward approves its mapping (feed page, Mapping) ...
  await page.goto(`${BACKEND}#/feed/${feedId}`);
  await page.getByTestId("propose-mappings").click();
  const mapping = page.locator('[data-testid="mapping-row"][data-column="BEST_FCF"]');
  await expect(mapping.getByTestId("pending-mapping")).toBeVisible({ timeout: 60_000 });
  await mapping.getByRole("radio").first().check();
  await mapping.getByTestId("approve-mapping").click();
  await expect(mapping.getByTestId("pending-mapping")).toBeHidden({ timeout: 60_000 });

  // ... and the owner prepares and approves the new go-live (feed page, Go live)
  await page.getByTestId("prepare-go-live").click();
  await expect(page.getByTestId("go-live-summary")).toBeVisible({ timeout: 120_000 });
  // 7.17: the go-live of code with no passed pipeline run is refused, in words; then the pipeline is run and it goes through
  await page.getByTestId("approve-go-live").click();
  await expect(page.getByText(/Run the pipeline on the Code view first/)).toBeVisible({ timeout: 30_000 });
  await page.getByTestId("go-live-summary").getByRole("button", { name: "Run pipeline" }).click();
  await expect(page.getByTestId("go-live-summary").getByTestId("pipeline-panel")).toContainText("Latest result: Passed", { timeout: 120_000 });
  await page.getByTestId("approve-go-live").click();
  await expect(page.getByTestId("go-live-latest")).toContainText("2", { timeout: 60_000 });

  // code version 2 and its diff from version 1 (T3, T4)
  await page.reload();
  const code2 = page.getByTestId("section-code");
  await expect(code2.getByTestId("code-meta")).toContainText("Version 2", { timeout: 30_000 });
  const run2 = code2.getByTestId("pipeline-run").first(); // version 2 has its own run and its own commit
  await expect(run2).toContainText("Passed");
  expect(await run2.locator("code").first().textContent()).not.toBe(commit1);
  await code2.getByLabel("Compare with").selectOption("1");
  const diff = code2.getByTestId("code-diff");
  await expect(diff).toContainText("curated.sql");
  await expect(diff).toContainText("best_fcf");

  // 7.14 and 7.24: version 2 was held (negative BEST_SALES). Monitoring shows the feed red: its latest load is held. The
  // Exception manager lists the groups of flagged rows (a rule and a value pattern) across feeds: filter by the feed and by
  // version 2's held load, select all, Propose fixes (the agent proposes one per group), Approve selected fixes (the operator is steward and registered
  // owner), then Rerun: the held file is run again under the current configuration as a new, recorded load (the held one
  // stays held). Monitoring afterwards is no longer red.
  // 7.26: this block is Eden Exceptions' day after. Her bell has the held load and the missing delivery notices (operations is
  // hers, not Olive's); Olive's has only the owner steps, which come later.
  await page.goto(`${BACKEND}#/notifications`);
  await signIn(page, EXCEPTIONS);
  await expect(page.getByTestId("notifications")).toContainText(/Load held/, { timeout: 30_000 });
  await page.goto(`${BACKEND}#/monitoring`);
  const watched = page.getByTestId(`monitoring-row-${FEED_CODE}`);
  await expect(watched.getByTestId("severity")).toContainText("Red", { timeout: 30_000 });
  await expect(watched).toContainText("Latest load held");
  await expect(watched.getByTestId("held-loads")).not.toHaveText("0"); // this feed has held earlier deliveries too
  // the Exception manager, as Eden: filter by the feed, then by version 2's held load (the seeded Monday loads and every earlier
  // held delivery stay held and untouched: the newest held load is the file of version 2 received today; options run oldest first)
  const loadOptions = page.getByLabel("Load", { exact: true }).locator("option");
  async function openManager() {
    await page.goto(`${BACKEND}#/exceptions`);
    await page.getByLabel("Feed", { exact: true }).selectOption({ label: FEED_CODE });
    await expect.poll(() => loadOptions.count(), { timeout: 30_000 }).toBeGreaterThan(2);
    await page.getByLabel("Load", { exact: true }).selectOption((await loadOptions.last().getAttribute("value"))!);
  }
  await openManager();
  const manager = page.getByTestId("manager-table");
  await expect(manager.locator("tbody tr").first()).toBeVisible({ timeout: 30_000 });
  await expect(manager).toContainText("best_sales_not_negative", { timeout: 30_000 });
  // 7.25: a defect on version 2's BEST_SALES group, raised from here. The agent drafts the title and the description from the
  // evidence (one logged call, no defect yet); the person reads them and presses Raise. Then it is assigned and work starts.
  await manager.locator("tbody tr").filter({ hasText: "best_sales_not_negative" }).first().click();
  const groupDetail = page.getByTestId("manager-detail");
  await groupDetail.getByRole("button", { name: "Raise defect", exact: true }).click();
  const raiseDialog = page.getByRole("dialog", { name: "Raise defect", exact: true });
  await raiseDialog.getByRole("button", { name: "Draft with the agent" }).click();
  await expect(raiseDialog.getByLabel("Title")).toHaveValue(/best_sales_not_negative flags \d+ rows? of /, { timeout: 60_000 });
  await expect(raiseDialog.getByTestId("draft-note")).toContainText("the agent raises nothing");
  await expect(raiseDialog.getByRole("alert")).toHaveCount(0);
  await raiseDialog.getByRole("button", { name: "Raise", exact: true }).click();
  const raisedNote = raiseDialog.getByRole("status").filter({ hasText: "Raised DEF-" });
  await expect(raisedNote).toBeVisible({ timeout: 30_000 });
  const defectNumber = ((await raisedNote.textContent()) ?? "").match(/DEF-\d+/)![0];
  const defectId = ((await raisedNote.locator("a").getAttribute("href")) ?? "").replace("#/defects/", "");
  await page.keyboard.press("Escape");
  await page.goto(`${BACKEND}#/defects`);
  const defectRow = page.getByTestId(`defect-row-${defectNumber}`);
  await expect(defectRow).toContainText("exception group");
  await expect(defectRow.getByTestId("status-open")).toBeVisible();
  await defectRow.getByRole("link", { name: defectNumber }).click();
  const defectPage = page.getByTestId("defect-detail");
  await expect(defectPage.getByTestId("defect-evidence")).toBeVisible({ timeout: 30_000 });
  await defectPage.getByLabel("Assign to").selectOption({ label: "Olive Operator" });
  await defectPage.getByRole("button", { name: "Assign", exact: true }).click();
  await expect(defectPage.getByTestId("status-assigned")).toBeVisible({ timeout: 30_000 });
  await defectPage.getByRole("button", { name: "Start work" }).click();
  await expect(defectPage.getByTestId("status-in_progress")).toBeVisible({ timeout: 30_000 });
  await openManager();
  await expect(manager.locator("tbody tr").first()).toBeVisible({ timeout: 30_000 });
  const all = page.getByLabel("Select all groups on this page");
  await all.check();
  await page.getByRole("button", { name: "Propose fixes" }).click();
  await expect(page.getByTestId("manager-results")).toContainText("Nothing changes until people decide them", { timeout: 60_000 });
  await all.check();
  await page.getByRole("button", { name: "Approve selected fixes" }).click(); // Eden's step: the exception manager
  await expect(page.getByTestId("manager-results")).toContainText("approved", { timeout: 60_000 });
  // 7.26: the waivers now wait for the feed's registered owner, Olive: it is not Eden's step (she is not the data owner). The
  // notice is in Olive's bell; she approves them from the same page. Eden is not offered the owner's step again.
  await page.getByTestId("chip-status-waiting_owner").click();
  await expect(manager).toContainText("waiting owner", { timeout: 30_000 });
  await signIn(page, OPERATOR);
  await page.goto(`${BACKEND}#/notifications`);
  const waits = page.getByTestId("notification").filter({ hasText: "Waivers wait for you" });
  await expect(waits.first()).toContainText("as the data owner", { timeout: 30_000 });
  await openManager();
  await page.getByTestId("chip-status-waiting_owner").click();
  await expect(manager.locator("tbody tr").first()).toBeVisible({ timeout: 30_000 });
  await all.check();
  await page.getByRole("button", { name: "Approve selected fixes" }).click(); // Olive's step: the registered owner
  await expect(page.getByTestId("manager-results")).toContainText("approved", { timeout: 60_000 });
  await signIn(page, EXCEPTIONS); // back to Eden: her bell has the owner's decision; she reruns the load
  await page.goto(`${BACKEND}#/notifications`);
  await expect(page.getByTestId("notifications")).toContainText("Waiver decided", { timeout: 30_000 });
  await openManager();
  await page.getByTestId("chip-status-resolved").click(); // approved fixes make a group resolved; the rerun is chosen from them
  await expect(manager).toContainText("resolved", { timeout: 30_000 });
  await all.check();
  await page.getByLabel("Reason for the rerun").fill("The fixes are approved.");
  await page.getByRole("button", { name: "Rerun held load" }).click();
  await expect(page.getByTestId("manager-results")).toContainText("Rerun released: trust 97.1 (it was 88.6); 6 rows waived", { timeout: 120_000 });
  await page.goto(`${BACKEND}#/monitoring`);
  // green, or amber if the delivery was late; red only for today's own missing delivery, which is what a run after 19:00 UTC on a
  // weekday has (its first load then counts for tomorrow's delivery, see the Deliveries check): the held load is no reason for red
  await expect(async () => {
    const red = /Red/.test(await watched.getByTestId("severity").innerText());
    expect(!red || /Delivery missing/.test((await watched.textContent()) ?? "")).toBe(true);
  }).toPass({ timeout: 30_000 });
  await expect(watched).not.toContainText("Latest load held");
  await expect(watched.getByTestId("held-loads")).not.toHaveText("0"); // the earlier held loads were not touched
  // 7.25: Monitoring and the overview show the defect while it is open (it is in progress), by severity. The fix is in and the
  // rerun was released, so the person marks it fixed; the rerun is the next released load of the feed, and the rule flags no row
  // in it after the waivers: "Next load passed: verify?". A person verifies, then closes. Nothing moved it by itself.
  await expect(watched.getByTestId("open-defects")).toContainText("1 (");
  await expect(page.getByTestId("monitoring-defects")).toContainText("Open defects: 1 (");
  await page.goto(`${BACKEND}#/overview`);
  await expect(page.getByTestId("overview-defects")).toContainText("Open defects: 1 (", { timeout: 30_000 });
  await page.goto(`${BACKEND}#/defects/${defectId}`);
  await expect(defectPage.getByTestId("status-in_progress")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("next-load-passed")).toHaveCount(0); // not fixed yet: no helper
  await defectPage.getByRole("button", { name: "Mark fixed" }).click();
  const passed = page.getByTestId("next-load-passed");
  await expect(passed).toContainText("Next load passed", { timeout: 30_000 });
  await expect(passed).toContainText("best_sales_not_negative flagged no row in it");
  await expect(defectPage.getByTestId("status-fixed")).toBeVisible();
  await passed.getByRole("button", { name: "Mark verified" }).click();
  await expect(defectPage.getByTestId("status-verified")).toBeVisible({ timeout: 30_000 });
  await defectPage.getByRole("button", { name: "Close", exact: true }).click();
  await expect(defectPage.getByTestId("status-closed")).toBeVisible({ timeout: 30_000 });
  const timeline = page.getByTestId("defect-timeline");
  await expect(timeline).toContainText("raised it");
  await expect(timeline).toContainText("assigned it to Olive Operator");
  await expect(timeline).toContainText("moved it from verified to closed");
  await page.goto(`${BACKEND}#/feed/${feedId}/defects`); // the feed page's own tab, with the closed ones one chip away
  await page.getByTestId("chip-status-closed").click();
  await expect(page.getByTestId(`defect-row-${defectNumber}`)).toContainText("closed", { timeout: 30_000 });
  await page.goto(`${BACKEND}#/monitoring`);
  await expect(page.getByTestId("monitoring-defects")).toContainText("Open defects: none", { timeout: 30_000 });
  // the feed page's own Exceptions section is still there, and the deep link from Monitoring reaches it
  await page.goto(`${BACKEND}#/feed/${feedId}/exceptions`);
  await expect(page.getByTestId("section-exceptions")).toBeVisible({ timeout: 30_000 });
  await page.reload();
  await expect(page.getByTestId("section-loads").getByTestId("rerun-of").first()).toContainText("Rerun of load", { timeout: 30_000 });
  await signIn(page, OPERATOR); // Eden's day after is over: the rest of the demo is Olive's (glossary, audit, history)

  // 7.19, part B: the rerun released version 2, so BEST_FCF joined the feed's product. Riley, a consumer, finds it in the
  // data dictionary and as a column of the whole table (the file's own place: after the columns that precede it in the file).
  // 7.27: the product page shows no rows; "Get this data" does.
  const riley = await (await browser.newContext()).newPage();
  await riley.goto(`${CONSUMER}#/catalogue`);
  await signIn(riley, RILEY);
  await riley.getByTestId(`catalogue-product-${FEED_CODE}`).click();
  await expect(riley.getByTestId("product-dictionary")).toContainText(/best[ _]?fcf/i, { timeout: 60_000 });
  await expect(riley.getByTestId("product-preview")).toHaveCount(0);
  await expect(riley.getByTestId("product-freshness")).toContainText(/last released \d{4}-\d{2}-\d{2} \d{2}:\d{2} UTC/);
  await riley.getByTestId("whole-show").click();
  await expect(riley.getByTestId("result-grid")).toContainText(/best[ _]?fcf/i, { timeout: 60_000 });
  const header = (await riley.getByTestId("result-grid").getByRole("columnheader").allTextContents()).map((t) => t.toLowerCase());
  expect(header.findIndex((t) => /best[ _]?fcf/.test(t))).toBeGreaterThan(0);

  // 7.27: Riley asks for a part of the table. The same request with "in the US" first: the file's Country holds only ALL, so
  // the assistant says it could not map those words and invents no filter. Then the demo's own request, one edited chip,
  // the result, a CSV that equals it, a saved query, and that query run again from My saved queries.
  await riley.getByTestId("get-mode-part").check();
  const request = riley.getByLabel("Describe the part you need");
  await request.fill("Technology stocks in the US with P/E above 20: ticker, name, sector, P/E");
  await riley.getByTestId("query-build").click();
  await expect(riley.getByTestId("query-notes")).toContainText('Could not map: "in the US"', { timeout: 60_000 });
  const filters = riley.getByTestId("chips-filters");
  await expect(filters.getByRole("button", { name: /^Edit filter/ })).toHaveCount(2); // Sector and P/E: nothing for the US
  await expect(filters).not.toContainText(/country|\bUS\b/i);
  await riley.getByTestId("query-reset").click();
  await request.fill("Technology stocks with P/E above 20: ticker, name, sector, P/E");
  await riley.getByTestId("query-build").click();
  await expect(riley.getByTestId("query-proposal")).toContainText("Proposed by the query assistant. Nothing runs until you press Show result.");
  await expect(riley.getByTestId("query-notes")).toHaveCount(0);
  await expect(filters.getByRole("button", { name: /^Edit filter .* = Technology$/ })).toBeVisible();
  await filters.getByRole("button", { name: /^Edit filter .* > 20$/ }).click(); // edit one chip: 20 becomes 25
  await riley.getByLabel("Filter value").fill("25");
  await riley.getByRole("button", { name: "Apply filter" }).click();
  await riley.getByTestId("query-show").click();
  await expect(riley.getByTestId("result-count")).toContainText("4 rows match of 70 in the table", { timeout: 60_000 }); // counted from the fixture
  await expect(riley.getByTestId("result-asof")).toContainText(/As of the release of \d{4}-\d{2}-\d{2} \d{2}:\d{2} UTC/);
  const grid = riley.getByTestId("result-grid");
  await expect(grid.getByRole("row")).toHaveCount(5); // the header and the four rows
  const shown = (await grid.getByRole("row").allInnerTexts()).map((row) => row.split("\t").map((cell) => cell.trim()));
  const [csv] = await Promise.all([riley.waitForEvent("download"), riley.getByTestId("result-csv").click()]);
  const lines = readFileSync(await csv.path(), "utf-8").trim().split(/\r?\n/);
  expect(lines).toHaveLength(5);
  expect(lines[0].split(",")).toEqual(shown[0]); // the header the page shows is the header the file has
  expect(lines.slice(1).map((l) => l.split(",")[0])).toEqual(shown.slice(1).map((r) => r[0])); // and the rows are the same rows
  await riley.getByTestId("result-save").click();
  await riley.getByTestId("save-name").fill("Tech high P/E");
  await riley.getByTestId("save-confirm").click();
  await expect(riley.getByTestId("save-done")).toContainText('Saved as "Tech high P/E". It is in My saved queries.');
  await riley.getByRole("link", { name: "My saved queries" }).first().click();
  await expect(riley.getByTestId("saved-list")).toContainText("Tech high P/E");
  await riley.getByTestId("saved-run").click();
  await expect(riley.getByTestId("result-saved")).toHaveText('Result of "Tech high P/E", version 1', { timeout: 60_000 });
  await expect(riley.getByTestId("result-count")).toContainText("4 rows match of 70 in the table");

  // 7.23: Riley's bell. Accepting the type change told Riley once, by the product and the column; version 2 held for its
  // exceptions, so Riley was told the product was not refreshed. (The requests and the grant make Riley a consumer once.)
  await riley.goto(`${CONSUMER}#/notifications`);
  const notices = riley.getByTestId("notifications");
  await expect(notices).toContainText(/BEST_DPS in .* changed type/, { timeout: 30_000 });
  await expect(notices.getByTestId("notification").filter({ hasText: "changed type" })).toHaveCount(1);
  await expect(notices).toContainText(/was not refreshed today/);

  // 7.19, part A: the glossary owner uploads a file of elements (fixtures/glossary/sample_upload.csv). Every row is labelled,
  // a proposal is written for the new and the update rows only (the other four have no checkbox), the owner approves the
  // two with one click, and the element is in the glossary: the base for the next feed's auto-mapping.
  await page.goto(`${BACKEND}#/glossary`);
  await page.getByTestId("glossary-file").setInputFiles(`${REPO}fixtures/glossary/sample_upload.csv`);
  await page.getByTestId("upload-glossary").click();
  await expect(page.getByTestId("glossary-upload-row")).toHaveCount(6, { timeout: 30_000 });
  for (const label of ["new", "update", "unchanged", "invalid", "alias_conflict", "duplicate_in_file"]) {
    await expect(page.locator(`[data-testid="glossary-upload-row"][data-label="${label}"]`)).toHaveCount(1);
  }
  const conflict = page.locator('[data-testid="glossary-upload-row"][data-label="alias_conflict"]');
  await expect(conflict).toContainText("alias_conflict (close_price)"); // refused: another element owns closing_price
  await expect(page.locator('[data-testid="glossary-upload-row"][data-label="update"]')).toContainText("changes definition");
  await expect(page.getByRole("checkbox", { name: /^Select row/ })).toHaveCount(2); // only the new and the update row
  await page.getByLabel("Filter by label").selectOption("alias_conflict");
  await expect(page.getByTestId("glossary-upload-row")).toHaveCount(1);
  await page.getByLabel("Filter by label").selectOption("");
  await page.getByLabel("Select all pending rows").check();
  await page.getByTestId("approve-selected").click();
  await expect(page.getByTestId("glossary-import-result")).toContainText("Approved 2 · Rejected 0 · Refused 0", { timeout: 30_000 });
  await expect(page.locator('[data-testid="glossary-upload-row"][data-label="new"]')).toContainText("Approved by");
  // 7.37c: the sample's new row is payout_ratio (dividend_yield is now an alias of eqy_dvd_yld_ind)
  await page.getByTestId("glossary-search").fill("payout_ratio");
  await expect(page.getByTestId("glossary-table")).toContainText("payout_ratio", { timeout: 30_000 });
  // "Add element" is the same path with one row
  await page.getByRole("button", { name: "Add element" }).click();
  const add = page.getByTestId("add-element-form");
  await add.getByLabel("Key").fill("best_roe");
  await add.getByLabel("Name").fill("Best ROE");
  await add.getByLabel("Definition").fill("Consensus return on equity.");
  await add.getByRole("button", { name: "Propose this element" }).click();
  await expect(page.getByTestId("add-element-result")).toContainText("waits for the glossary owner", { timeout: 30_000 });
  await expect(page.getByTestId("glossary-upload-row")).toHaveCount(1, { timeout: 30_000 });
  await page.getByLabel("Select all pending rows").check();
  // 7.23: BEST_ROE is already a column of the product (it was requested while onboarding), so this "new" element is an update of
  // it, and changing its data type is breaking for the product's consumers: the panel says so and asks for the tick
  const roe = page.getByTestId("impact-panel");
  await expect(roe).toHaveAttribute("data-severity", "breaking", { timeout: 30_000 });
  await expect(roe).toContainText("BEST_ROE");
  await expect(page.getByTestId("approve-selected")).toBeDisabled();
  await page.getByTestId("impact-seen").check();
  await page.getByTestId("approve-selected").click();
  await expect(page.getByTestId("glossary-import-result")).toContainText("Approved 1 · Rejected 0 · Refused 0", { timeout: 30_000 });

  // T5: the overview, Daily and Monthly
  await page.goto(`${BACKEND}#/overview`);
  await page.getByRole("button", { name: "Monthly" }).click();
  await expect(page.getByTestId("overview-drift")).toContainText(FEED_CODE, { timeout: 30_000 });
  await expect(page.getByTestId("overview-actions")).toContainText("applied by agents");
  await expect(page.getByTestId("overview-exceptions")).toContainText("resolved by agent proposals"); // 7.14
  await expect(page.getByTestId("overview-exceptions")).toContainText("Reruns:");
  // 7.21: the recurring feeds by on-time share, worst first (here one feed)
  await expect(page.getByTestId("overview-deliveries-row").filter({ hasText: FEED_CODE })).toContainText("%", { timeout: 30_000 });
  await page.getByRole("button", { name: "Daily" }).click();
  await expect(page.getByTestId("overview-drift")).toContainText(FEED_CODE);

  // 7.15: a report (yesterday's: the demo's loads are today, so it is quiet; the job makes one every morning), its narrative
  // apart from its numbers, then the audit view of the month and its CSV
  await page.goto(`${BACKEND}#/reports`);
  await page.getByRole("button", { name: "Make yesterday's report (data owner)" }).click();
  await expect(page.getByText("Yesterday's report was made: version 1.")).toBeVisible({ timeout: 60_000 });
  await page.getByTestId("report-row").first().getByRole("link").click();
  await expect(page.getByTestId("report-narrative")).toContainText("separate from the numbers", { timeout: 30_000 });
  await expect(page.getByTestId("report-totals")).toContainText("Average trust score");
  await page.goto(`${BACKEND}#/audit`);
  const audit = page.getByTestId("audit");
  await expect(audit.getByTestId("audit-row").first()).toBeVisible({ timeout: 30_000 });
  await expect(audit.getByTestId("audit-row").filter({ hasText: "rerun of load" })).toHaveCount(1); // only version 2's load was rerun
  await expect(audit.getByTestId("audit-row").filter({ hasText: "(waiver)" }).first()).toBeVisible();
  await expect(audit.getByTestId("audit-row").filter({ hasText: /version \d+/ }).first()).toBeVisible();
  const [download] = await Promise.all([page.waitForEvent("download"), audit.getByRole("button", { name: "Download CSV" }).click()]);
  expect(download.suggestedFilename()).toMatch(/^audit-\d{4}-\d{2}\.csv$/);
  await expect(audit.getByTestId("audit-row").filter({ hasText: "erased profiles" })).toHaveCount(1); // 7.16: the erase
  // 7.19: the two uploads (the sample file, the one-row Add element) and the three decisions on their rows
  await expect(audit.getByTestId("audit-row").filter({ hasText: "uploaded glossary upload" })).toHaveCount(2);
  await expect(audit.getByTestId("audit-row").filter({ hasText: "approved glossary import" })).toHaveCount(3);
  await expect(audit.getByTestId("audit-row").filter({ hasText: "sample_upload.csv: 1 new, 1 update, 1 unchanged" })).toHaveCount(1);

  // 7.16: Reports on the history seeded after code version 1 (above): the same rule failed on every Monday, so Reports shows
  // one weekday pattern and a report of yesterday has numbers. "Preview today so far" counts today like a report and stores
  // nothing.
  await page.goto(`${BACKEND}#/reports`);
  const reportRows = page.getByTestId("report-row");
  await expect(reportRows).toHaveCount(1, { timeout: 30_000 }); // yesterday's report of the 7.15 step, version 1
  await page.getByRole("button", { name: "Preview today so far (data owner)" }).click();
  const preview = page.getByTestId("report-preview");
  await expect(preview).toContainText("Preview: not stored", { timeout: 30_000 });
  await expect(preview.getByTestId("report-totals")).toContainText("Loads");
  await expect(reportRows).toHaveCount(1); // the preview stored nothing
  await page.getByRole("button", { name: "Make yesterday's report (data owner)" }).click();
  await expect(page.getByText("Yesterday's report was made: version 2.")).toBeVisible({ timeout: 60_000 });
  await expect(reportRows).toHaveCount(2);
  await reportRows.first().getByRole("link").click();
  await expect(page.getByTestId("report-totals")).toContainText("Loads1", { timeout: 30_000 }); // yesterday's history load
  const patterns = page.getByTestId("report-patterns");
  await expect(patterns).toContainText("best_sales_not_negative");
  await expect(patterns).toContainText("every Monday: 3 of 3 loads");
  await expect(patterns.locator("li")).toHaveCount(1); // one pattern: the weekday one
  // the duplicate-key rules fail on every load of the file: once, in their own section, not as a pattern for every weekday
  const always = page.getByTestId("report-always-failing");
  await expect(always).toContainText("fails on every load");
  await expect(always).toContainText("one_row_per_ticker");

  // 7.16: the feed's History still says who erased profile 2, and why each other profile stays
  await page.goto(`${BACKEND}#/feed/${feedId}`);
  const history = page.getByTestId("profile-history");
  await expect(history.getByTestId("history-profile-1")).toContainText("kept: its registration", { timeout: 30_000 });
  await expect(history.getByTestId("history-profile-2")).toContainText("erased by");

  // 7.18: Settings (read only): each agent and its provider; EXTERNAL_AGENT_FOR is not set, so every agent is the model's
  await page.goto(`${BACKEND}#/settings`);
  await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("agent-MappingAgent")).toContainText("mock", { timeout: 30_000 });
  await expect(page.getByTestId("external-agent")).toContainText("EXTERNAL_AGENT_FOR is not set");

  // 7.23: the feed's Impact tab: the lineage from the file to Riley, and the recent changes with who approved each
  await page.goto(`${BACKEND}#/feed/${feedId}`);
  await page.getByTestId("feed-tab-impact").click();
  await expect(page.getByTestId("lineage-svg")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("lineage-words")).toContainText("BEST_DPS");
  await expect(page.getByTestId("lineage-words")).toContainText("Riley Requester");
  const changes = page.getByTestId("recent-change");
  await expect(changes.filter({ hasText: "BEST_DPS" }).first()).toContainText("Breaking");
  await expect(changes.filter({ hasText: "BEST_DPS" }).first()).toContainText("Olive Operator");
  await expect(changes.filter({ hasText: "not refreshed" }).first()).toContainText("system");
  // and the Glossary says what uses an element
  const usage = await (await page.request.get(`${BACKEND}api/amaze/glossary/usage`, { headers: { "x-dev-user": "dev-operator" } })).json() as
    Record<string, { feeds: number; product_columns: number }>;
  const [usedKey, used] = Object.entries(usage).find(([, u]) => u.feeds > 0 && u.product_columns > 0)!;
  await page.goto(`${BACKEND}#/glossary`);
  await page.getByTestId("glossary-search").fill(usedKey);
  await expect(page.getByTestId(`used-by-${usedKey}`)).toHaveText(
    `Used by ${used.feeds} feed${used.feeds === 1 ? "" : "s"}, ${used.product_columns} product column${used.product_columns === 1 ? "" : "s"}`,
    { timeout: 30_000 });

  // 7.23, part B: the security master uploaded again as a new feed. Amaze says the data already exists, with the product, and
  // never blocks: continuing is recorded on the new feed's onboarding timeline.
  await page.goto(`${BACKEND}#/onboardings`);
  await page.getByTestId("onboard-a-file").click();
  await page.getByTestId("upload-file").setInputFiles(FILE);
  await page.getByTestId("upload-send").click();
  const overlap = page.getByTestId("overlap-panel");
  await expect(overlap).toBeVisible({ timeout: 60_000 });
  await expect(overlap).toContainText(new RegExp(`\\d+% of these columns are already loaded by ${FEED_CODE}, product: `));
  await expect(overlap.getByRole("link", { name: "Open the existing product" })).toHaveAttribute("href", `#/feed/${feedId}`);
  await overlap.getByRole("button", { name: "Continue onboarding" }).click();
  await expect(page.getByTestId("overlap-continuing")).toBeVisible();
  await page.getByTestId("upload-feed-code").fill(`${FEED_CODE}_again`);
  await page.getByTestId("upload-schedule-kind-one_time").check();
  await page.getByTestId("upload-confirm").click();
  await expect(page).toHaveURL(/#\/onboarding\//, { timeout: 60_000 });
  await page.getByRole("tab", { name: "Timeline" }).click();
  await expect(page.getByTestId("agent-timeline")).toContainText("overlap_choice", { timeout: 30_000 });
});

// keeps the unused import honest for tooling that lists spec files
export const specFile = fileURLToPath(import.meta.url);
