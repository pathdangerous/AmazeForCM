import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { renderWithTheme, stubFetch } from "../test/fixtures";
import SuggestedDefects from "./SuggestedDefects";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Phase 7.25, T4: the Suggested block. A stubbed API; no model is called.
const LIST = "GET /api/amaze/defects/suggestions";
const RULE = { source_kind: "rule_failure", source_ref: "f1|r", marker: "load-5", feed_id: "f1", feed_code: "BEST_SEC", rule_key: "r",
  title: "r fails in BEST_SEC, 3 loads in a row", reason: "r still flags rows in the newest 3 loads in a row." };
const REFERRAL = { source_kind: "provider_referral", source_ref: "f1|r|9", marker: "", feed_id: "f1", feed_code: "BEST_SEC", rule_key: "r",
  title: "BEST_SEC sent r values the provider must correct", reason: "Referred to the provider by dev-data-steward: Ask them." };
const found = (...suggestions: unknown[]) => ({ outcome: "suggestions_found", suggestions });

test("each suggestion shows its kind, feed, rule and the reason it was found", async () => {
  stubFetch({ [LIST]: found(RULE, REFERRAL) });
  renderWithTheme(<SuggestedDefects devUser="dev-data-steward" />);
  const rule = await screen.findByTestId("suggestion-rule_failure");
  expect(rule.textContent).toContain("r fails in BEST_SEC, 3 loads in a row");
  expect(rule.textContent).toContain("fails load after load");
  expect(rule.textContent).toContain("BEST_SEC");
  expect(rule.textContent).toContain("r still flags rows in the newest 3 loads in a row.");
  expect((within(rule).getByRole("link", { name: "BEST_SEC" }) as HTMLAnchorElement).getAttribute("href")).toBe("#/feed/f1");
  expect(screen.getByTestId("suggestion-provider_referral").textContent).toContain("referred to the provider");
});

test("nothing suggested is said in words", async () => {
  stubFetch({ [LIST]: { outcome: "no_suggestions" } });
  renderWithTheme(<SuggestedDefects devUser="dev-data-steward" />);
  expect((await screen.findByTestId("suggested-none")).textContent).toBe("Nothing is suggested now.");
});

test("Dismiss records the source and its marker, then reads the list again without it", async () => {
  const routes: Record<string, unknown> = { [LIST]: found(RULE, REFERRAL),
    "POST /api/amaze/defects/suggestions/dismiss": { outcome: "suggestion_dismissed" } };
  const stub = stubFetch(routes);
  renderWithTheme(<SuggestedDefects devUser="dev-data-steward" />);
  const rule = await screen.findByTestId("suggestion-rule_failure");
  routes[LIST] = found(REFERRAL); // the next read has no rule failure
  fireEvent.click(within(rule).getByRole("button", { name: "Dismiss: r fails in BEST_SEC, 3 loads in a row" }));
  await waitFor(() => expect(screen.queryByTestId("suggestion-rule_failure")).toBeNull());
  const call = stub.mock.calls.find(([u]) => String(u).endsWith("/suggestions/dismiss"))!;
  expect(JSON.parse(String(call[1]!.body))).toEqual({ source_kind: "rule_failure", source_ref: "f1|r", marker: "load-5" });
  expect(screen.getByTestId("suggestion-provider_referral")).toBeTruthy();
});

test("Raise defect raises with the suggestion's own source and then reads the list again", async () => {
  const routes: Record<string, unknown> = { [LIST]: found(RULE), "POST /api/amaze/defects": { outcome: "raised", told: [],
    defect: { id: "d1", number: "DEF-0001", severity: "low" } } };
  const stub = stubFetch(routes);
  const onRaised = vi.fn();
  renderWithTheme(<SuggestedDefects devUser="dev-data-steward" onRaised={onRaised} />);
  const rule = await screen.findByTestId("suggestion-rule_failure");
  routes[LIST] = { outcome: "no_suggestions" }; // once raised, the source is no longer suggested
  fireEvent.click(within(rule).getByRole("button", { name: "Raise defect" }));
  expect((screen.getByLabelText(/Title/) as HTMLInputElement).value).toBe("r fails in BEST_SEC, 3 loads in a row");
  expect((screen.getByLabelText("What is wrong") as HTMLTextAreaElement).value).toBe("r still flags rows in the newest 3 loads in a row.");
  fireEvent.click(screen.getByRole("button", { name: "Raise" }));
  await waitFor(() => expect(onRaised).toHaveBeenCalled());
  const call = stub.mock.calls.find(([u]) => String(u) === "/api/amaze/defects")!;
  expect(JSON.parse(String(call[1]!.body))).toMatchObject({ source_kind: "rule_failure", source_ref: "f1|r" });
  await waitFor(() => expect(screen.getByTestId("suggested-none")).toBeTruthy());
});

test("a read that fails is said", async () => {
  stubFetch({});
  renderWithTheme(<SuggestedDefects devUser="dev-data-steward" />);
  expect((await screen.findByRole("alert")).textContent).toContain("returned HTTP 404");
});
