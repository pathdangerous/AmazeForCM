import { expect, test } from "@playwright/test";
import { BACKEND, CONSUMER, consume, upload, walk } from "../operator_flow";

// The operator story of phase 7.8 (plan goal 1): one operator uploads the synthetic security master, walks the nine
// steps of the workspace (one edited proposal, flagged rules rejected), the first load is released, and a consumer
// downloads and shows the whole table (phase 7.27: there is no preview). Mock provider, four-eyes off (the default of REQUIRE_FOUR_EYES in the run).
//   cd e2e; npx playwright test tests/operator_story.spec.ts

test("the operator story: upload, ten steps (7.31b: Schedule & SLA), release, download and show the whole table", async ({ browser }) => {
  const backend = await (await browser.newContext()).newPage();
  await upload(backend);
  await walk(backend);
  await consume(browser);
});

test("the three personas switch apps and retain identity on local ports", async ({ page }) => {
  await page.goto(BACKEND);
  const picker = page.getByTestId("dev-user");
  // phase 7.26: Operator, Exceptions, User, each with one line saying its job; Eden stays in the backend app
  await expect(picker.locator("option")).toHaveCount(3);
  expect(await picker.locator("option").evaluateAll((o) => o.map((x) => (x as HTMLOptionElement).value))).toEqual([
    "dev-operator", "dev-exceptions", "dev-requester"]);
  await expect(picker).toHaveValue("dev-operator");
  await expect(page.getByTestId("persona-line")).toContainText("Operator: onboards a feed");
  // phase 7.26: each persona lands on its own page and sees its own menu first, the rest under More
  const menu = page.getByRole("navigation", { name: "Main" });
  await expect(page).toHaveURL(`${BACKEND}#/onboardings`);
  await expect(menu.getByRole("link", { name: "Onboardings" })).toBeVisible();
  await expect(menu.getByRole("link", { name: "Glossary" })).toBeVisible();
  await expect(menu.getByRole("link", { name: "Monitoring" })).toHaveCount(0);
  await picker.selectOption("dev-exceptions");
  await expect(page).toHaveURL(`${BACKEND}#/monitoring`);
  await expect(page.getByTestId("signed-in-as")).toContainText("Eden Exceptions");
  await expect(page.getByTestId("persona-line")).toContainText("Exceptions: runs the day after");
  await expect(menu.getByRole("link", { name: "Exception manager" })).toBeVisible();
  await expect(menu.getByRole("link", { name: "Onboardings" })).toHaveCount(0);
  await menu.getByTestId("nav-more").click();
  await expect(menu.getByRole("link", { name: "Onboardings" })).toBeVisible(); // read-only for Eden, but not hidden
  await picker.selectOption("dev-operator");
  await expect(page.getByTestId("signed-in-as")).toContainText("Olive Operator");
  await expect(page).toHaveURL(`${BACKEND}#/onboardings`);
  await picker.selectOption("dev-requester");
  await expect(page).toHaveURL(CONSUMER);
  await expect(picker).toHaveValue("dev-requester");
  await expect(page.getByTestId("signed-in-as")).toContainText("Riley Requester");
  await page.reload();
  await expect(picker).toHaveValue("dev-requester");
  await picker.selectOption("dev-operator");
  await expect(page).toHaveURL(`${BACKEND}#/onboardings`); // the backend app again: Olive lands on her own page
  await expect(picker).toHaveValue("dev-operator");
  await expect(page.getByTestId("signed-in-as")).toContainText("Olive Operator");
});
