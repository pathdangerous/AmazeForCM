import { expect, type Browser, type Page } from "@playwright/test";
import { fileURLToPath } from "node:url";

// The operator's path of phase 7.8 (plan goal 1), written once and used by two specs: e2e/tests/operator_story.spec.ts
// (the test) and e2e/screens/workspace.spec.ts (the same path with shots). One operator (Olive Operator, four-eyes
// off) uploads the synthetic security master, walks the ten steps of the workspace (7.31b: Schedule & SLA after the
// rules; one edited proposal, flagged
// rules rejected), the first load is released, and a consumer finds the product, previews it and downloads it.
// Mock provider (LLM_PROVIDER=mock), amaze_test / e2e_story. NOT RUN when written (budget rule of the session).

export const BACKEND = "http://127.0.0.1:5173/";
export const CONSUMER = "http://127.0.0.1:5174/market/";
export const REPO = fileURLToPath(new URL("../", import.meta.url));
export const OPERATOR = ["dev-operator", "Olive Operator"] as const;
export const EXCEPTIONS = ["dev-exceptions", "Eden Exceptions"] as const; // phase 7.26: the day after, and Load now
export const RILEY =["dev-requester", "Riley Requester"] as const;
export const FILE = `${REPO}fixtures/synthetic/Synthetic_Security_Master.xlsx`;
export const FEED_CODE = "syn_security_master";
export const FEED_NAME = "Synthetic security master";

// A hook the screens run passes to take a shot at a named point; the story passes none.
export type Shot = (page: Page, name: string) => Promise<void>;
const none: Shot = async () => {};

export async function signIn(page: Page, [id, name]: readonly [string, string]) {
  await page.getByTestId("dev-user").selectOption(id);
  await expect(page.getByTestId("signed-in-as")).toContainText(name);
}

// Wait until the agent is not working, then decide what is pending on the current step.
async function settle(page: Page) {
  await expect(page.getByTestId("workspace-working")).toBeHidden({ timeout: 180_000 });
  await expect(page.getByTestId("step-loading")).toBeHidden();
}

export async function upload(page: Page, shot: Shot = none) {
  await page.goto(`${BACKEND}#/onboardings`);
  await signIn(page, OPERATOR);
  await shot(page, "W1-onboardings");
  await page.getByTestId("onboard-a-file").click();
  await expect(page.getByTestId("upload-empty")).toBeVisible();
  await page.getByTestId("upload-file").setInputFiles(FILE);
  await page.getByTestId("upload-send").click();
  await expect(page.getByTestId("upload-preview")).toBeVisible({ timeout: 60_000 });
  await page.getByTestId("upload-feed-code").fill(FEED_CODE);
  await page.getByTestId("upload-feed-name").fill(FEED_NAME);
  // phase 7.21: "Recurring feed or one-time load?" has no default and is required before the feed is created
  await expect(page.getByTestId("upload-confirm")).toBeDisabled();
  await page.getByTestId("upload-schedule-kind-recurring").check();
  await page.getByTestId("upload-schedule-frequency").selectOption("business_days");
  await page.getByTestId("upload-schedule-time").fill("07:00");
  await page.getByTestId("upload-schedule-grace").fill("60");
  await shot(page, "W2-upload-preview");
  await page.getByTestId("upload-confirm").click();
  await expect(page).toHaveURL(/#\/onboarding\//, { timeout: 60_000 });
}

// Walk the workspace to "The product is ready for consumers." Returns how many steps had pending items decided.
// hooks: something to do once on the first sight of a step, keyed by its test id ("step-profile", "step-rules"); the
// operator story passes none, the demo story (7.12) passes the profile and rules extras.
export type StepHooks = Record<string, (page: Page) => Promise<void>>;

export async function walk(page: Page, shot: Shot = none, hooks: StepHooks = {}) {
  let edited = false;
  let requested = false; // 7.22: one cannot-map column is requested, the others are ignored
  const hooked = new Set<string>();
  for (let turn = 0; turn < 40; turn++) {
    await settle(page);
    if (await page.getByText("The product is ready for consumers.").isVisible()) break;
    const current = page.locator('[data-testid^="step-"][aria-current="step"]');
    const step = (await current.count()) > 0 ? ((await current.first().getAttribute("data-testid")) ?? "step") : "step";
    await shot(page, `W3-${String(turn).padStart(2, "0")}-${step}`);
    // A screenshot can span an automatically completed step. Re-read the real
    // current step before deciding anything, rather than acting on a stale snapshot.
    await settle(page);
    const stepChanged = async () => (await current.count()) > 0
      && (await current.first().getAttribute("data-testid")) !== step;
    if (await stepChanged()) continue;
    if (step === "step-schedule") {
      // 7.31b: Schedule & SLA, after the rules. No agent; the schedule from the upload is enough to go on, and the step
      // names the optional parts not set yet
      await expect(page.getByTestId("schedule-step")).toBeVisible();
      await expect(page.getByTestId("schedule-current")).toContainText("Recurring");
      await expect(page.getByTestId("schedule-step-not-set")).toContainText(/Not set yet: |Everything in this step is set/);
    }
    if (hooks[step] && !hooked.has(step)) {
      hooked.add(step);
      await hooks[step](page);
      await settle(page);
    }

    // 7.31c: columns no glossary element fits are chosen on the Glossary requests step. Ignore the first one (it is left
    // out, not loaded) and Request a glossary element for every other one; the step's agent drafts them and they are
    // approved below, each element then its mapping. Approve & next waits until each column has a choice. The buttons are
    // hidden while a choice is being saved, so each wait is for them to come back.
    const cannotMap = page.getByTestId("cannot-map");
    if (await cannotMap.isVisible()) {
      const buttons = cannotMap.getByRole("button", { name: /^(Ignore|Request) / });
      await buttons.first().waitFor({ state: "visible", timeout: 10_000 }).catch(() => {});
      const ignoreOne = cannotMap.getByRole("button", { name: /^Ignore (?!all)/ }).first();
      if (!requested && (await ignoreOne.count()) > 0) {
        await ignoreOne.click();
        requested = true; // "decided": one column is ignored, once
        await settle(page);
        await buttons.first().waitFor({ state: "visible", timeout: 10_000 }).catch(() => {});
      }
      const requestAll = cannotMap.getByRole("button", { name: "Request all undecided" });
      if (await requestAll.isVisible()) {
        await requestAll.click();
        await expect(requestAll).toBeHidden({ timeout: 30_000 }); // the step's agent is now drafting
        await settle(page);
      }
      const one = cannotMap.getByRole("button", { name: /^Request glossary element for / });
      while ((await one.count()) > 0) {
        const name = (await one.first().getAttribute("aria-label"))!;
        await one.first().click();
        await expect(page.getByRole("button", { name, exact: true })).toBeHidden({ timeout: 30_000 });
        await settle(page);
        await buttons.first().waitFor({ state: "visible", timeout: 5_000 }).catch(() => {});
      }
      if (hooks["step-glossary-drafted"] && !hooked.has("step-glossary-drafted")) {
        hooked.add("step-glossary-drafted");
        await hooks["step-glossary-drafted"](page);
      }
    }

    if (await page.getByTestId("summary-page").isVisible()) {
      // 7.17: the go-live needs a passed pipeline run of the code it pins
      const pipeline = page.getByTestId("summary-page").getByTestId("pipeline-panel");
      if (!((await pipeline.textContent()) ?? "").includes("Latest result: Passed")) {
        await pipeline.getByRole("button", { name: "Run pipeline" }).click();
        await expect(pipeline).toContainText("Latest result: Passed", { timeout: 120_000 });
      }
      await page.getByLabel("Open to every user").check(); // the owner chooses visibility at go-live
    } else {
      // one proposal is edited on the first step that offers an Edit button
      // 7.37a: visible ones only, and one that goes away is no edit. D8's SHORTNAME now maps to the Bloomberg short_name at
      // 0.95 (a pre-accepted card that keeps its Edit); while the next step loads, that card is still in the page for a
      // moment, and a click on it would wait for a button that is gone
      const edit = page.getByRole("button", { name: "Edit", exact: true }).filter({ visible: true });
      if (!edited && (await edit.count()) > 0 && await edit.first().click({ timeout: 5_000 }).then(() => true, () => false)) {
        const text = page.getByLabel("Definition").or(page.getByLabel("Description")).first();
        if (await text.isVisible()) {
          await text.fill(`${await text.inputValue()} (checked by the operator)`);
          await page.getByRole("button", { name: "Save edit" }).click();
          edited = true;
          await settle(page);
        }
      }
      // rules that flag rows are rejected, everything else approved; a choice takes its first option
      const items = page.locator('[data-testid^="item-"]:not([data-testid^="item-badge"]):not([data-testid="item-decider"])');
      for (let i = 0; i < 200; i++) {
        // open = still has an Approve button (a "Pre-accepted" card offers Reject and Edit only)
        const open = items.filter({ has: page.getByRole("button", { name: "Approve", exact: true }) });
        const before = await open.count();
        if (before === 0) break;
        const card = open.first();
        const id = await card.getAttribute("data-testid"); // pin the card: the list may still be filling in
        const flagged = /Flags \d+ of \d+ rows/.test((await card.textContent()) ?? "");
        const choice = card.getByRole("combobox");
        if (!flagged && (await choice.count()) > 0) await choice.selectOption({ index: 1 });
        if (flagged) {
          await card.getByRole("button", { name: "Reject", exact: true }).click();
          await card.getByLabel("Why it is rejected").fill("Flags too many rows for a demo feed");
          await card.getByRole("button", { name: "Confirm", exact: true }).click();
        } else {
          await card.getByRole("button", { name: "Approve", exact: true }).click();
        }
        // wait for the decision to show (the card loses its Approve button) before the next one. The card is pinned by
        // its id (7.22): counting the open cards is not enough, a card may appear while another is decided
        await expect(page.getByTestId(id!).getByRole("button", { name: "Approve", exact: true })).toHaveCount(0, { timeout: 60_000 });
        await settle(page);
      }
    }
    const next = page.getByTestId("workspace-approve");
    const ready = page.getByText("The product is ready for consumers.");
    // the last step's approval may already have finished the onboarding: then there is nothing more to approve
    await expect(async () => {
      if (await ready.isVisible()) return;
      if (await stepChanged()) return; // an automatic transition needs a fresh decision pass
      await expect(next).toBeEnabled({ timeout: 1_000 });
    }).toPass({ timeout: 30_000 });
    if (await ready.isVisible()) break;
    if (await stepChanged()) continue;
    await next.click();
  }
  await expect(page.getByText("The product is ready for consumers.")).toBeVisible();
  await shot(page, "W4-product-ready");
}

export async function consume(browser: Browser, shot: Shot = none) {
  const consumer = await (await browser.newContext()).newPage();
  await consumer.goto(`${CONSUMER}#/catalogue`);
  await signIn(consumer, RILEY);
  await consumer.getByTestId(`catalogue-product-${FEED_CODE}`).click();
  // phase 7.27: the page opens on what the data is and "Get this data", never on rows
  await expect(consumer.getByTestId("get-data")).toBeVisible({ timeout: 60_000 });
  await expect(consumer.getByTestId("product-dictionary")).toBeVisible();
  await expect(consumer.getByTestId("product-preview")).toHaveCount(0);
  await shot(consumer, "W5-product-page");
  const download = consumer.waitForEvent("download");
  await consumer.getByTestId("whole-csv").click();
  expect((await download).suggestedFilename()).toMatch(/\.csv$/);
  const xlsx = consumer.waitForEvent("download");
  await consumer.getByTestId("whole-xlsx").click();
  expect((await xlsx).suggestedFilename()).toMatch(/\.xlsx$/);
  await consumer.getByTestId("whole-show").click();
  await expect(consumer.getByTestId("result-count")).toContainText("rows match", { timeout: 60_000 });
  await shot(consumer, "W6-whole-table");
}
