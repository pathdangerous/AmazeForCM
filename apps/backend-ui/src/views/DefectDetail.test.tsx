import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { renderWithTheme, stubFetch } from "../test/fixtures";
import DefectDetail from "./DefectDetail";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Phase 7.25, T5: one defect, its evidence, its timeline and only the moves the server allows. A stubbed API; no model is called.
const PEOPLE = { "dev-data-steward": "Sam Steward", "dev-data-owner": "Devon Owner", "dev-backend-team": "Blake Backend" };
const defect = (over = {}) => ({
  id: "d1", number: "DEF-0001", title: "BEST_SALES is flagged", source_kind: "exception_group", source_ref: "f1|r|9.9", feed_id: "f1",
  feed_code: "BEST_SEC", product_id: null, product_code: "best_sec", rule_key: "best_sales_not_negative", element_key: "best_sales",
  owner: "dev-data-owner", created_by: "dev-backend-team", created_at: "2026-11-24T08:00:00Z", status: "open", assignee: null,
  severity: "high", updated_at: "2026-11-24T08:00:00Z", closed_at: null, due_at: "2026-11-27T08:00:00Z", overdue: false, age_days: 6,
  recurred: false, next_load_passed: null, ...over,
});
const event = (n: number, over = {}) => ({ id: `e${n}`, seq: n, defect_id: "d1", event: "raised", from_value: null, to_value: "open",
  actor: "dev-backend-team", note: null, related_defect_id: null, related_number: null, detail: {}, created_at: "2026-11-24T08:00:00Z", ...over });
const detail = (over = {}, d = {}) => ({
  outcome: "defect_found", defect: defect(d), description: "Eight negative values.", evidence: { rows_flagged: 8, samples: [{ row_number: 4 }] },
  events: [event(1)], allowed_moves: ["assigned", "rejected", "duplicate", "wont_fix"], duplicate_of: null,
  sla_days: { critical: 1, high: 3, medium: 7, low: 14 }, ...over });
const GET = "GET /api/amaze/defects/d1";
const CHANGED = { outcome: "defect_changed", defect: defect(), told: [] };
const posted = (stub: ReturnType<typeof stubFetch>, tail: string) => {
  const call = stub.mock.calls.filter(([u, i]) => String(u) === `/api/amaze/defects/d1/${tail}` && i?.method === "POST").at(-1);
  return call ? JSON.parse(String(call[1]!.body)) : undefined; // the latest one
};
const show = (routes: Record<string, unknown>, roles: string[] = ["exception_manager"]) => {
  if (!(GET in routes)) routes[GET] = detail(); // the object itself is the stub's, so a test may change an answer later
  const stub = stubFetch(routes);
  renderWithTheme(<DefectDetail id="d1" devUser="dev-data-owner" people={PEOPLE} roles={roles} />);
  return stub;
};

// Phase 7.26: assign, status moves, severity and reopen are the exception manager's; a comment is every backend role's.
test("a person who is not the exception manager sees the defect and may comment, but nothing else", async () => {
  show({ [GET]: detail({}, { status: "fixed" }) }, ["data_steward", "backend_team"]);
  await screen.findByTestId("defect-detail");
  expect(screen.getByTestId("defect-read-only").textContent).toMatch(/exception manager/i);
  for (const name of ["Assign", "Change severity", "Start work", "Reject", "Won't fix", "Link duplicate", "Reopen"]) {
    expect(screen.queryByRole("button", { name }), name).toBeNull();
  }
  expect(screen.getByRole("button", { name: "Add comment" })).toBeTruthy();
  expect(screen.getByTestId("defect-description").textContent).toContain("Eight negative values."); // data stays visible
});

test("the exception manager gets the actions and no read-only line", async () => {
  show({}, ["exception_manager", "operations"]);
  await screen.findByTestId("defect-actions");
  expect(screen.getByRole("button", { name: "Assign" })).toBeTruthy();
  expect(screen.queryByTestId("defect-read-only")).toBeNull();
});

test("the header, the summary, the description, the evidence and the timeline", async () => {
  show({ [GET]: detail({ events: [event(1), event(2, { event: "assigned", from_value: null, to_value: "dev-data-steward", actor: "dev-data-owner" }),
    event(3, { event: "status", from_value: "open", to_value: "assigned", actor: "dev-data-owner" }),
    event(4, { event: "comment", note: "Looking at it.", actor: "dev-data-steward", to_value: null }),
    event(5, { event: "linked", to_value: null }),
    event(6, { event: "severity", from_value: "medium", to_value: "high", actor: "dev-data-owner" })] }) });
  expect((await screen.findByRole("heading", { level: 2 })).textContent).toBe("DEF-0001: BEST_SALES is flagged");
  expect(screen.getByTestId("severity-high").textContent).toBe("high");
  expect(screen.getByTestId("status-open").textContent).toBe("open");
  const text = screen.getByTestId("defect-detail").textContent ?? "";
  for (const fact of ["BEST_SEC", "best_sec", "exception group", "f1|r|9.9", "best_sales_not_negative", "Devon Owner", "Blake Backend"]) {
    expect(text).toContain(fact);
  }
  expect(screen.getByTestId("defect-due").textContent).toContain("3 days for high");
  expect(screen.getByTestId("defect-description").textContent).toBe("Eight negative values.");
  expect(screen.getByTestId("defect-evidence").textContent).toContain("rows_flagged");
  const timeline = screen.getByTestId("defect-timeline").textContent ?? "";
  expect(timeline).toContain("Blake Backend raised it");
  expect(timeline).toContain("Devon Owner assigned it to Sam Steward");
  expect(timeline).toContain("moved it from open to assigned");
  expect(timeline).toContain("Sam Steward commented");
  expect(timeline).toContain("Looking at it.");
  expect(timeline).toContain("saw the source again");
  expect(timeline).toContain("changed the severity from medium to high");
});

test("Assign posts the chosen person and reads the defect again", async () => {
  const routes: Record<string, unknown> = { "POST /api/amaze/defects/d1/assign": CHANGED };
  const stub = show(routes);
  await screen.findByTestId("defect-actions");
  expect((screen.getByRole("button", { name: "Assign" }) as HTMLButtonElement).disabled).toBe(true);
  routes[GET] = detail({}, { status: "assigned", assignee: "dev-data-steward" });
  fireEvent.change(screen.getByLabelText("Assign to"), { target: { value: "dev-data-steward" } });
  fireEvent.click(screen.getByRole("button", { name: "Assign" }));
  await waitFor(() => expect(posted(stub, "assign")).toEqual({ assignee: "dev-data-steward" }));
  await waitFor(() => expect(screen.getByTestId("status-assigned")).toBeTruthy());
});

test("only the moves the server allows are buttons: an open defect has no step, a fixed one has Mark verified", async () => {
  show({});
  await screen.findByTestId("defect-actions");
  for (const name of ["Start work", "Mark fixed", "Mark verified", "Close"]) expect(screen.queryByRole("button", { name })).toBeNull();
  expect(screen.getByRole("button", { name: "Reject" })).toBeTruthy();
  cleanup();
  show({ [GET]: detail({ allowed_moves: ["verified", "rejected", "duplicate", "wont_fix"] }, { status: "fixed" }) });
  await screen.findByRole("button", { name: "Mark verified" });
  expect(screen.queryByRole("button", { name: "Start work" })).toBeNull();
});

test("a move posts its target, and a refusal is shown in words and changes nothing", async () => {
  const stub = show({ [GET]: detail({ allowed_moves: ["fixed", "rejected", "duplicate", "wont_fix"] }, { status: "in_progress" }),
    "POST /api/amaze/defects/d1/status": { outcome: "move_not_allowed", number: "DEF-0001", status: "in_progress", to: "fixed", allowed: [],
      reason: "A in progress defect cannot go to fixed." } });
  fireEvent.click(await screen.findByRole("button", { name: "Mark fixed" }));
  expect((await screen.findByTestId("defect-refused")).textContent).toBe("A in progress defect cannot go to fixed.");
  expect(posted(stub, "status")).toEqual({ to: "fixed" });
});

test("won't fix sends its reason, and without one the server's refusal is shown", async () => {
  const stub = show({ "POST /api/amaze/defects/d1/status": { outcome: "reason_required", number: "DEF-0001" } });
  fireEvent.click(await screen.findByRole("button", { name: "Won't fix" }));
  expect((await screen.findByTestId("defect-refused")).textContent).toContain("cannot be set to won't fix without a reason");
  fireEvent.change(screen.getByLabelText(/Reason/), { target: { value: "The provider will not change it." } });
  fireEvent.click(screen.getByRole("button", { name: "Won't fix" }));
  await waitFor(() => expect(posted(stub, "status")).toEqual({ to: "wont_fix", note: "The provider will not change it." }));
});

test("Link duplicate sends the number it duplicates and is disabled until one is typed", async () => {
  const stub = show({ "POST /api/amaze/defects/d1/status": CHANGED });
  await screen.findByTestId("defect-actions");
  const link = screen.getByRole("button", { name: "Link duplicate" }) as HTMLButtonElement;
  expect(link.disabled).toBe(true);
  fireEvent.change(screen.getByLabelText(/Duplicate of/), { target: { value: " DEF-0007 " } });
  fireEvent.click(link);
  await waitFor(() => expect(posted(stub, "status")).toEqual({ to: "duplicate", duplicate_of: "DEF-0007" }));
});

test("the severity is changed by name", async () => {
  const stub = show({ "POST /api/amaze/defects/d1/severity": CHANGED });
  await screen.findByTestId("defect-actions");
  const change = screen.getByRole("button", { name: "Change severity" }) as HTMLButtonElement;
  expect(change.disabled).toBe(true); // the same severity
  fireEvent.change(screen.getByLabelText("Severity"), { target: { value: "critical" } });
  fireEvent.click(change);
  await waitFor(() => expect(posted(stub, "severity")).toEqual({ severity: "critical" }));
});

test("a comment is posted and the box is cleared", async () => {
  const stub = show({ "POST /api/amaze/defects/d1/comment": CHANGED });
  await screen.findByTestId("defect-actions");
  const add = screen.getByRole("button", { name: "Add comment" }) as HTMLButtonElement;
  expect(add.disabled).toBe(true);
  fireEvent.change(screen.getByLabelText("Comment"), { target: { value: "  The provider says Monday.  " } });
  fireEvent.click(add);
  await waitFor(() => expect(posted(stub, "comment")).toEqual({ note: "The provider says Monday." }));
  await waitFor(() => expect((screen.getByLabelText("Comment") as HTMLTextAreaElement).value).toBe(""));
});

test("Next load passed: verify? names the load and Mark verified moves the defect to verified", async () => {
  const stub = show({ [GET]: detail({ allowed_moves: ["verified", "rejected", "duplicate", "wont_fix"] }, {
    status: "fixed", next_load_passed: { load_id: "l7", received_at: "2026-11-30T08:00:00Z", trust_score: 100 } }),
    "POST /api/amaze/defects/d1/status": CHANGED });
  const banner = await screen.findByTestId("next-load-passed");
  expect(banner.textContent).toContain("Next load passed");
  expect(banner.textContent).toContain("best_sales_not_negative flagged no row in it");
  expect(banner.textContent).toContain("trust score 100");
  fireEvent.click(within(banner).getByRole("button", { name: "Mark verified" }));
  await waitFor(() => expect(posted(stub, "status")).toEqual({ to: "verified" }));
});

test("Recurred says the source showed again and Reopen reopens it", async () => {
  const stub = show({ [GET]: detail({ allowed_moves: [] }, { status: "closed", closed_at: "2026-11-28T08:00:00Z", recurred: true }),
    "POST /api/amaze/defects/d1/reopen": CHANGED });
  const banner = await screen.findByTestId("recurred");
  expect(banner.textContent).toContain("Recurred: this exception group showed again after the defect was closed.");
  expect(screen.queryByTestId("defect-actions")).toBeNull(); // closed: no moves
  expect(screen.getAllByRole("button", { name: "Reopen" })).toHaveLength(1); // one button, in the banner
  fireEvent.click(within(banner).getByRole("button", { name: "Reopen" }));
  await waitFor(() => expect(posted(stub, "reopen")).toEqual({}));
});

test("a closed defect that has not recurred can still be reopened; a rejected one cannot", async () => {
  show({ [GET]: detail({ allowed_moves: [] }, { status: "closed", closed_at: "2026-11-28T08:00:00Z" }) });
  expect(await screen.findByRole("button", { name: "Reopen" })).toBeTruthy();
  cleanup();
  show({ [GET]: detail({ allowed_moves: [] }, { status: "rejected" }) });
  await screen.findByTestId("defect-detail");
  expect(screen.queryByRole("button", { name: "Reopen" })).toBeNull();
});

test("a duplicate names the defect it duplicates", async () => {
  show({ [GET]: detail({ allowed_moves: [], duplicate_of: "DEF-0007", events: [event(1), event(2, { event: "status", from_value: "open",
    to_value: "duplicate", related_number: "DEF-0007" })] }, { status: "duplicate" }) });
  await screen.findByTestId("defect-detail");
  expect(screen.getByTestId("defect-detail").textContent).toContain("Duplicate ofDEF-0007");
  expect(screen.getByTestId("defect-timeline").textContent).toContain("(a duplicate of DEF-0007)");
});

test("a defect that does not exist is said, and a read that fails is said", async () => {
  stubFetch({ [GET]: { outcome: "defect_not_found", ref: "d1" } });
  renderWithTheme(<DefectDetail id="d1" devUser="dev-data-owner" people={PEOPLE} />);
  expect((await screen.findByRole("alert")).textContent).toBe("That defect does not exist.");
  cleanup();
  stubFetch({});
  renderWithTheme(<DefectDetail id="d1" devUser="dev-data-owner" people={PEOPLE} />);
  expect((await screen.findByRole("alert")).textContent).toContain("returned HTTP 404");
});
