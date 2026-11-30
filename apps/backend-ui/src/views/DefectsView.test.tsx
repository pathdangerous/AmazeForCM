import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { renderWithTheme, stubFetch } from "../test/fixtures";
import DefectsView from "./DefectsView";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Phase 7.25, T5: Govern -> Defects. A stubbed API; no model is called.
const PEOPLE = { "dev-data-steward": "Sam Steward" };
const SLA = { critical: 1, high: 3, medium: 7, low: 14 };
const COUNTS = { by_status: { open: 1, assigned: 0, in_progress: 0, fixed: 0, verified: 0, closed: 0, rejected: 0, duplicate: 0, wont_fix: 0 },
  by_severity: { critical: 0, high: 0, medium: 1, low: 0 }, active: 1, overdue: 0 };
const row = (over = {}) => ({
  id: "d1", number: "DEF-0001", title: "Prices are stale", source_kind: "manual", source_ref: "manual|1", feed_id: null, feed_code: null,
  product_id: null, product_code: null, rule_key: null, element_key: null, owner: "dev-backend-team", created_by: "dev-backend-team",
  created_at: "2026-11-30T08:00:00Z", status: "open", assignee: null, severity: "medium", updated_at: "2026-11-30T08:00:00Z",
  closed_at: null, due_at: "2026-12-07T08:00:00Z", overdue: false, age_days: 0, recurred: false, next_load_passed: null, ...over });
const LIST = "GET /api/amaze/defects?status=active";
const found = (...defects: unknown[]) => ({ outcome: "defects_found", page: 1, page_size: 25, total: defects.length,
  as_of: "2026-11-30T09:00:00Z", sla_days: SLA, defects, counts: COUNTS });
const SUGGESTIONS = "GET /api/amaze/defects/suggestions";

test("the page has the list, New defect and the Suggested block", async () => {
  stubFetch({ [LIST]: found(row()), [SUGGESTIONS]: { outcome: "no_suggestions" } });
  renderWithTheme(<DefectsView devUser="dev-backend-team" people={PEOPLE} defectId={null} />);
  expect((await screen.findByRole("heading", { level: 2 })).textContent).toBe("Defects");
  await screen.findByTestId("defect-row-DEF-0001");
  expect(screen.getByRole("button", { name: "New defect" })).toBeTruthy();
  expect((await screen.findByTestId("suggested-none")).textContent).toBe("Nothing is suggested now.");
});

test("a defect raised by hand is in the list when it reads again", async () => {
  const routes: Record<string, unknown> = { [LIST]: { outcome: "no_defects", reason: "no_defects_raised", sla_days: SLA, counts: { ...COUNTS, active: 0 } },
    [SUGGESTIONS]: { outcome: "no_suggestions" },
    "POST /api/amaze/defects": { outcome: "raised", told: [], defect: row() } };
  stubFetch(routes);
  renderWithTheme(<DefectsView devUser="dev-backend-team" people={PEOPLE} defectId={null} />);
  expect((await screen.findByTestId("defects-none")).textContent).toBe("No defect has been raised yet.");
  fireEvent.click(screen.getByRole("button", { name: "New defect" }));
  fireEvent.change(screen.getByLabelText(/Title/), { target: { value: "Prices are stale" } });
  routes[LIST] = found(row());
  fireEvent.click(screen.getByRole("button", { name: "Raise" }));
  await waitFor(() => expect(screen.getByTestId("defect-row-DEF-0001")).toBeTruthy());
});

test("a defect id shows that defect and not the list", async () => {
  stubFetch({ "GET /api/amaze/defects/d1": { outcome: "defect_not_found", ref: "d1" } });
  renderWithTheme(<DefectsView devUser="dev-backend-team" people={PEOPLE} defectId="d1" />);
  expect((await screen.findByRole("alert")).textContent).toBe("That defect does not exist.");
  expect(screen.queryByTestId("defects-list")).toBeNull();
});
