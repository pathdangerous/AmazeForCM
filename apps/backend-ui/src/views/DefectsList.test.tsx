import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { renderWithTheme, stubFetch } from "../test/fixtures";
import DefectsList from "./DefectsList";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Phase 7.25, T5: the Defects list, its chips and its filters. A stubbed API; no model is called.
const PEOPLE = { "dev-data-steward": "Sam Steward", "dev-data-owner": "Devon Owner" };
const row = (over = {}) => ({
  id: "d1", number: "DEF-0001", title: "BEST_SALES is flagged", source_kind: "exception_group", source_ref: "f1|r|9", feed_id: "f1",
  feed_code: "BEST_SEC", product_id: null, product_code: null, rule_key: "r", element_key: null, owner: "dev-data-owner",
  created_by: "dev-backend-team", created_at: "2026-11-24T08:00:00Z", status: "open", assignee: null, severity: "high",
  updated_at: "2026-11-24T08:00:00Z", closed_at: null, due_at: "2026-11-27T08:00:00Z", overdue: false, age_days: 6, recurred: false,
  next_load_passed: null, ...over,
});
const counts = (over = {}) => ({
  by_status: { open: 2, assigned: 1, in_progress: 0, fixed: 1, verified: 0, closed: 3, rejected: 0, duplicate: 0, wont_fix: 0 },
  by_severity: { critical: 1, high: 2, medium: 1, low: 0 }, active: 4, overdue: 1, ...over,
});
const SLA = { critical: 1, high: 3, medium: 7, low: 14 };
const found = (defects: unknown[], over = {}) => ({ outcome: "defects_found", page: 1, page_size: 25, total: defects.length,
  as_of: "2026-11-30T09:00:00Z", sla_days: SLA, defects, counts: counts(), ...over });
const ACTIVE = "GET /api/amaze/defects?status=active";

test("the chips count every defect, in words, and the SLA is stated", async () => {
  stubFetch({ [ACTIVE]: found([row()]) });
  renderWithTheme(<DefectsList devUser="dev-backend-team" people={PEOPLE} />);
  await screen.findByTestId("defect-row-DEF-0001");
  expect(screen.getByTestId("chip-status-active").textContent).toBe("active 4");
  expect(screen.getByTestId("chip-status-in_progress").textContent).toBe("in progress 0");
  expect(screen.getByTestId("chip-status-closed").textContent).toBe("closed 3");
  expect(screen.getByTestId("chip-severity-high").textContent).toBe("high (active) 2");
  expect(screen.getByTestId("count-overdue").textContent).toBe("overdue 1");
  expect(screen.getByTestId("defects-sla").textContent).toContain("critical 1 day, high 3 days, medium 7 days, low 14 days");
});

test("a chip says whether it is pressed, and the active one starts pressed", async () => {
  stubFetch({ [ACTIVE]: found([row()]), "GET /api/amaze/defects?status=closed": found([row({ status: "closed" })]) });
  renderWithTheme(<DefectsList devUser="dev-backend-team" people={PEOPLE} />);
  await screen.findByTestId("defect-row-DEF-0001");
  expect(screen.getByTestId("chip-status-active").getAttribute("aria-pressed")).toBe("true");
  expect(screen.getByTestId("chip-status-closed").getAttribute("aria-pressed")).toBe("false");
  fireEvent.click(screen.getByTestId("chip-status-closed"));
  await waitFor(() => expect(screen.getByTestId("chip-status-closed").getAttribute("aria-pressed")).toBe("true"));
  expect(screen.getByTestId("chip-status-active").getAttribute("aria-pressed")).toBe("false");
});

test("a row has its number as a link, severity and status in words, the feed, the assignee and the due date", async () => {
  stubFetch({ [ACTIVE]: found([row({ status: "assigned", assignee: "dev-data-steward" })]) });
  renderWithTheme(<DefectsList devUser="dev-backend-team" people={PEOPLE} />);
  const r = await screen.findByTestId("defect-row-DEF-0001");
  expect((within(r).getByRole("link", { name: "DEF-0001" }) as HTMLAnchorElement).getAttribute("href")).toBe("#/defects/d1");
  expect(within(r).getByTestId("severity-high").textContent).toBe("high");
  expect(within(r).getByTestId("status-assigned").textContent).toBe("assigned");
  expect(r.textContent).toContain("BEST_SALES is flagged");
  expect(r.textContent).toContain("exception group");
  expect(r.textContent).toContain("BEST_SEC");
  expect(r.textContent).toContain("Sam Steward");
  expect(r.textContent).toContain("6 d");
});

test("overdue, recurred and a passed next load are chips with words, not colours", async () => {
  stubFetch({ [ACTIVE]: found([
    row({ overdue: true }),
    row({ id: "d2", number: "DEF-0002", status: "closed", recurred: true }),
    row({ id: "d3", number: "DEF-0003", status: "fixed", next_load_passed: { load_id: "l1", received_at: "2026-11-30T08:00:00Z", trust_score: 100 } })]) });
  renderWithTheme(<DefectsList devUser="dev-backend-team" people={PEOPLE} />);
  await screen.findByTestId("defect-row-DEF-0001");
  expect(within(screen.getByTestId("defect-row-DEF-0001")).getByTestId("flag-overdue").textContent).toBe("Overdue");
  expect(within(screen.getByTestId("defect-row-DEF-0002")).getByTestId("flag-recurred").textContent).toBe("Recurred");
  expect(within(screen.getByTestId("defect-row-DEF-0003")).getByTestId("flag-next-load").textContent).toBe("Next load passed: verify?");
});

test("a chip and a filter read the list again with that filter and go back to the first page", async () => {
  const stub = stubFetch({ [ACTIVE]: found([row()]), "GET /api/amaze/defects?status=closed": found([row({ status: "closed" })]),
    "GET /api/amaze/defects?status=active&severity=high": found([row()]),
    "GET /api/amaze/defects?status=active&source=held_load": { outcome: "no_defects", reason: "nothing_matches_the_filters", sla_days: SLA, counts: counts() } });
  renderWithTheme(<DefectsList devUser="dev-backend-team" people={PEOPLE} />);
  await screen.findByTestId("defect-row-DEF-0001");
  fireEvent.click(screen.getByTestId("chip-status-closed"));
  await waitFor(() => expect(stub.mock.calls.some(([u]) => String(u) === "/api/amaze/defects?status=closed")).toBe(true));
  fireEvent.click(screen.getByTestId("chip-status-active"));
  fireEvent.click(screen.getByTestId("chip-severity-high"));
  await waitFor(() => expect(stub.mock.calls.some(([u]) => String(u) === "/api/amaze/defects?status=active&severity=high")).toBe(true));
  fireEvent.click(screen.getByTestId("chip-severity-high")); // a second press clears it
  fireEvent.change(screen.getByLabelText("Source"), { target: { value: "held_load" } });
  expect((await screen.findByTestId("defects-none")).textContent).toBe("No defect matches these filters.");
});

test("the age and the assignee filters are sent as the API takes them", async () => {
  const stub = stubFetch({ [ACTIVE]: found([row()]), "GET /api/amaze/defects?status=active&assignee=dev-data-steward": found([row()]),
    "GET /api/amaze/defects?status=active&assignee=dev-data-steward&age=5": found([row()]) });
  renderWithTheme(<DefectsList devUser="dev-backend-team" people={PEOPLE} />);
  await screen.findByTestId("defect-row-DEF-0001");
  fireEvent.change(screen.getByLabelText("Assignee"), { target: { value: "dev-data-steward" } });
  fireEvent.change(screen.getByLabelText("Older than (days)"), { target: { value: "5x" } }); // letters are dropped
  await waitFor(() => expect(stub.mock.calls.some(([u]) => String(u).endsWith("assignee=dev-data-steward&age=5"))).toBe(true));
});

test("an empty repository says so, and a feed's tab is locked to its feed", async () => {
  const stub = stubFetch({ "GET /api/amaze/defects?status=active&feed=f1":
    { outcome: "no_defects", reason: "no_defects_raised", sla_days: SLA, counts: counts({ active: 0 }) } });
  renderWithTheme(<DefectsList devUser="dev-backend-team" people={PEOPLE} feedId="f1" />);
  expect((await screen.findByTestId("defects-none")).textContent).toBe("No defect has been raised yet.");
  expect(screen.queryByLabelText("Feed")).toBeNull(); // the feed is fixed
  expect(stub.mock.calls.some(([u]) => String(u).includes("feed=f1"))).toBe(true);
});

test("pages are 25 rows and Next page asks for the next one", async () => {
  const stub = stubFetch({ [ACTIVE]: found([row()], { total: 30 }),
    "GET /api/amaze/defects?status=active&page=2": found([row({ id: "d9", number: "DEF-0009" })], { total: 30, page: 2 }) });
  renderWithTheme(<DefectsList devUser="dev-backend-team" people={PEOPLE} />);
  await screen.findByText("Page 1 of 2");
  fireEvent.click(screen.getByRole("button", { name: "Next page" }));
  await screen.findByTestId("defect-row-DEF-0009");
  expect(stub.mock.calls.some(([u]) => String(u).endsWith("page=2"))).toBe(true);
});

test("a read that fails is said", async () => {
  stubFetch({});
  renderWithTheme(<DefectsList devUser="dev-backend-team" people={PEOPLE} />);
  expect((await screen.findByRole("alert")).textContent).toContain("returned HTTP 404");
});
