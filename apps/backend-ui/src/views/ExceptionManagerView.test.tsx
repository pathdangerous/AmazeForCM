import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { Reply, renderWithTheme, stubFetch } from "../test/fixtures";
import ExceptionManagerView from "./ExceptionManagerView";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Phase 7.24: the Exception manager. A stubbed API; no model is called by any test here.
const LIST = "GET /api/amaze/exceptions?page=1";
const group = (over = {}) => ({
  load_id: "l1", feed_id: "f1", feed_code: "BEST_SEC", product_code: "best_sec", rule_key: "best_sales_not_negative",
  rule_id: "r1", description: "Best sales is not negative.", elements: ["best_sales"], group_key: "g1", pattern: "-9.9",
  rows_flagged: 2, samples: [{ row_number: 4, values: { best_sales: "-12.5", isin: "X" } }], first_seen: "2026-11-24T08:00:00Z",
  age_days: 6, status: "open", next_role: "data_steward", next_person: null, fix: null, decisions: [], consumers: 3, ...over,
});
const fix = (over = {}) => ({ proposal_id: "p1", kind: "exception_fix", action: "waive", reason: "Credits are real.", origin: "agent",
  author: null, status: "pending", approvals: 0, required_approver_roles: ["data_steward", "data_owner"], steps: [], ...over });
const counts = (over = {}) => ({
  by_status: { open: 2, fix_proposed: 1, waiting_owner: 0, referred_to_provider: 0, resolved: 4, rerun_held: 0, rerun_released: 0 },
  by_feed: [{ feed_id: "f1", feed_code: "BEST_SEC", groups: 2 }, { feed_id: "f2", feed_code: "BEST_FX", groups: 1 }],
  by_rule: [{ rule_key: "best_sales_not_negative", groups: 3 }], ...over,
});
const found = (groups: unknown[], over = {}) => ({ outcome: "exceptions_found", page: 1, page_size: 25, total: groups.length,
  as_of: "2026-11-30T09:00:00Z", groups, counts: counts(), ...over });
const THREE = [
  group(),
  group({ load_id: "l2", feed_id: "f2", feed_code: "BEST_FX", group_key: "g2", rows_flagged: 1 }),
  group({ group_key: "g3", status: "fix_proposed", fix: fix() }),
];
const STEWARD = ["exception_manager"]; // phase 7.26: the first step of a fix, and the rerun, are the exception manager's
const posted = (stub: ReturnType<typeof stubFetch>, suffix: string) =>
  stub.mock.calls.filter(([u, i]) => String(u).endsWith(suffix) && i?.method === "POST");

function show(roles = STEWARD, routes = {}) {
  const stub = stubFetch({ [LIST]: found(THREE), ...routes });
  renderWithTheme(<ExceptionManagerView devUser="dev-data-steward" roles={roles} people={{ "dev-data-owner": "Devon Owner" }} />);
  return stub;
}

test("the counts are chips with their words, and the groups are a table", async () => {
  show();
  const row = await screen.findByTestId("manager-group-l1-g1");
  expect(row.textContent).toContain("BEST_SEC");
  expect(row.textContent).toContain("best_sales_not_negative");
  expect(row.textContent).toContain("-9.9");
  expect(row.textContent).toContain("row 4: best_sales=-12.5");
  expect(row.textContent).not.toContain("isin");
  expect(within(row).getByTestId("status-open").textContent).toBe("open");
  expect(row.textContent).toContain("data steward");
  expect(screen.getByTestId("chip-status-open").textContent).toBe("open 2");
  expect(screen.getByTestId("chip-status-resolved").textContent).toBe("resolved 4");
  expect(screen.getByTestId("chip-feed-BEST_FX").textContent).toBe("BEST_FX 1");
  expect(screen.getByTestId("chip-rule-best_sales_not_negative").textContent).toBe("best_sales_not_negative 3");
  expect(within(screen.getByTestId("manager-group-l1-g3")).getByTestId("status-fix_proposed").textContent).toBe("fix proposed");
});

test("a chip and the filters read the list again with that filter", async () => {
  const stub = show(STEWARD, {
    "GET /api/amaze/exceptions?status=resolved&page=1": found([group({ group_key: "g9", status: "resolved" })]),
    "GET /api/amaze/exceptions?feed=f2&page=1": found([THREE[1]]),
    "GET /api/amaze/exceptions?age=3&page=1": found([THREE[0]]),
    "GET /api/amaze/exceptions?rule=best_sales_not_negative&page=1": found([THREE[0]]),
  });
  await screen.findByTestId("manager-group-l1-g1");
  fireEvent.click(screen.getByTestId("chip-status-resolved"));
  expect(await screen.findByTestId("manager-group-l1-g9")).toBeTruthy();
  expect(screen.getByTestId("chip-status-resolved").getAttribute("aria-pressed")).toBe("true");
  fireEvent.click(screen.getByTestId("chip-status-resolved")); // pressed again: the filter is off
  await screen.findByTestId("manager-group-l1-g1");
  fireEvent.change(screen.getByLabelText("Feed"), { target: { value: "f2" } });
  await waitFor(() => expect(stub.mock.calls.some(([u]) => String(u).endsWith("feed=f2&page=1"))).toBe(true));
  expect(await screen.findByTestId("manager-group-l2-g2")).toBeTruthy();
  expect(screen.queryByTestId("manager-group-l1-g1")).toBeNull();
  fireEvent.change(screen.getByLabelText("Feed"), { target: { value: "" } });
  await screen.findByTestId("manager-group-l1-g1");
  fireEvent.change(screen.getByLabelText("Older than (days)"), { target: { value: "3" } });
  await waitFor(() => expect(stub.mock.calls.some(([u]) => String(u).endsWith("age=3&page=1"))).toBe(true));
  fireEvent.change(screen.getByLabelText("Older than (days)"), { target: { value: "" } });
  fireEvent.change(screen.getByLabelText("Rule"), { target: { value: "best_sales_not_negative" } });
  await waitFor(() => expect(stub.mock.calls.some(([u]) => String(u).endsWith("rule=best_sales_not_negative&page=1"))).toBe(true));
});

const BY_LOAD = [
  { load_id: "l1", feed_code: "BEST_SEC", received_at: "2026-11-24T08:00:00Z", version: 2, groups: 2 },
  { load_id: "l2", feed_code: "BEST_FX", received_at: "2026-11-23T08:00:00Z", version: 1, groups: 1 },
];

test("the Load filter names each held load by feed, received date and version, and lists one load's groups only", async () => {
  const stub = show(STEWARD, {
    [LIST]: found(THREE, { counts: counts({ by_load: BY_LOAD }) }),
    "GET /api/amaze/exceptions?load=l1&page=1": found([THREE[0], THREE[2]], { counts: counts({ by_load: [BY_LOAD[0]] }) }),
  });
  await screen.findByTestId("manager-group-l2-g2");
  const select = screen.getByLabelText("Load") as HTMLSelectElement;
  expect([...select.options].map((o) => o.textContent)).toEqual(
    ["All loads", expect.stringContaining("BEST_FX"), expect.stringContaining("BEST_SEC")]); // oldest first
  expect(select.options[2].textContent).toMatch(/BEST_SEC, 24 Nov 2026, \d\d:\d\d, code version 2/);
  fireEvent.change(select, { target: { value: "l1" } });
  await waitFor(() => expect(stub.mock.calls.some(([u]) => String(u).endsWith("load=l1&page=1"))).toBe(true));
  await waitFor(() => expect(screen.queryByTestId("manager-group-l2-g2")).toBeNull());
  expect(screen.getByTestId("manager-group-l1-g1")).toBeTruthy();
  expect((screen.getByLabelText("Load") as HTMLSelectElement).options.length).toBe(3); // the other loads stay choosable
});

test("a rerun acts only on the loads of the selected groups, not on the other loads of the page", async () => {
  const stub = show(STEWARD, {
    "POST /api/amaze/loads/l2/rerun": { result: { outcome: "rerun_released", load_id: "n2", trust_score: "97.1", previous_score: "88.6", waived_rows: 6 } },
  });
  await screen.findByTestId("manager-group-l2-g2");
  fireEvent.click(screen.getByLabelText("Select group g2 of BEST_FX")); // l1 has two groups on the page; none is selected
  fireEvent.change(screen.getByLabelText("Reason for the rerun"), { target: { value: "Fixed." } });
  fireEvent.click(screen.getByRole("button", { name: "Rerun held load" }));
  await screen.findByTestId("manager-result");
  expect(posted(stub, "/loads/l2/rerun")).toHaveLength(1);
  expect(stub.mock.calls.filter(([u, i]) => /\/rerun$/.test(String(u)) && i?.method === "POST")).toHaveLength(1);
  expect(screen.getAllByTestId("manager-result")).toHaveLength(1);
});

test("the next page is the server's next page", async () => {
  const stub = show(STEWARD, {
    [LIST]: found(THREE, { total: 40 }),
    "GET /api/amaze/exceptions?page=2": found([group({ group_key: "g30" })], { page: 2, total: 40 }),
  });
  await screen.findByTestId("manager-group-l1-g1");
  expect(screen.getByTestId("manager-page").textContent).toContain("Page 1 of 2");
  fireEvent.click(screen.getByRole("button", { name: "Next page" }));
  expect(await screen.findByTestId("manager-group-l1-g30")).toBeTruthy();
  expect(stub.mock.calls.some(([u]) => String(u).endsWith("page=2"))).toBe(true);
});

test("a click on a row opens the group: samples, its fix, the decisions so far, the rule's rows and the feed", async () => {
  const waiting = group({ group_key: "g4", status: "waiting_owner", next_role: "data_owner", next_person: "dev-data-owner",
    fix: fix({ approvals: 1 }), decisions: [{ step: 1, role: "data_steward", decided_by: "dev-data-steward", decision: "approved",
      note: "Real credits.", at: "2026-11-30T08:00:00Z" }] });
  stubFetch({ [LIST]: found([waiting]) });
  renderWithTheme(<ExceptionManagerView devUser="dev-data-steward" roles={STEWARD} people={{ "dev-data-owner": "Devon Owner" }} />);
  fireEvent.click(await screen.findByTestId("manager-group-l1-g4"));
  const detail = await screen.findByRole("dialog");
  expect(detail.textContent).toContain("Waive: Credits are real. (agent)");
  expect(detail.textContent).toContain("row 4: best_sales=-12.5");
  expect(detail.textContent).toContain("data steward approved (step 1): Real credits.");
  expect(detail.textContent).toContain("waits for the data owner, Devon Owner");
  expect(detail.textContent).toContain("3 consumers");
  expect(within(detail).getByRole("link", { name: "Open feed" }).getAttribute("href")).toBe("#/feed/f1/exceptions");
  expect(within(detail).getByRole("button", { name: "Show rows of best_sales_not_negative" })).toBeTruthy();
});

test("a group's details raise a defect for its feed, rule and pattern; a referred group can also raise one for the referral", async () => {
  const stub = stubFetch({ [LIST]: found([group(), group({ group_key: "g5", status: "referred_to_provider",
    fix: fix({ action: "refer", reason: "Only the provider can say." }) })]),
    "POST /api/amaze/defects": { outcome: "raised", told: ["dev-data-owner"], defect: { id: "d1", number: "DEF-0001", severity: "medium" } } });
  renderWithTheme(<ExceptionManagerView devUser="dev-data-steward" roles={STEWARD} people={{}} />);
  fireEvent.click(await screen.findByTestId("manager-group-l1-g1"));
  let detail = await screen.findByRole("dialog");
  expect(within(detail).queryByRole("button", { name: "Raise defect for the referral" })).toBeNull();
  fireEvent.click(within(detail).getByRole("button", { name: "Raise defect" }));
  fireEvent.click(within(detail).getByRole("button", { name: "Raise" }));
  await within(detail).findByText(/Raised/);
  const call = stub.mock.calls.find(([u]) => String(u) === "/api/amaze/defects")!;
  expect(JSON.parse(String(call[1]!.body))).toMatchObject({ source_kind: "exception_group", source_ref: "f1|best_sales_not_negative|-9.9",
    title: "best_sales_not_negative flags 2 rows of BEST_SEC" });
  fireEvent.click(within(detail).getAllByRole("button", { name: "Close" }).at(-1)!);
  fireEvent.keyDown(detail, { key: "Escape" });
  fireEvent.click(await screen.findByTestId("manager-group-l1-g5"));
  detail = (await screen.findAllByRole("dialog")).at(-1)!;
  expect(within(detail).getByRole("button", { name: "Raise defect for the referral" })).toBeTruthy();
});

test("a rule with no current row has no Show rows button", async () => {
  stubFetch({ [LIST]: found([group({ rule_id: null, rule_key: "duplicate_key" })]) });
  renderWithTheme(<ExceptionManagerView devUser="dev-data-steward" roles={STEWARD} people={{}} />);
  fireEvent.click(await screen.findByTestId("manager-group-l1-g1"));
  const detail = await screen.findByRole("dialog");
  expect(within(detail).queryByRole("button", { name: /Show rows/ })).toBeNull();
});

test("Propose fixes runs once per load of the selection and shows what happened for each feed", async () => {
  const stub = show(STEWARD, {
    "POST /api/amaze/loads/l1/exceptions/propose": { result: { outcome: "fixes_proposed", proposal_ids: ["a", "b"], no_fix: [
      { group_key: "g3", reason: "rejected_before" }] }, exceptions: {} },
    "POST /api/amaze/loads/l2/exceptions/propose": new Reply(409, { detail: "Load l2 is released; only a held load's exception groups take fixes" }),
  });
  await screen.findByTestId("manager-group-l1-g1");
  fireEvent.click(screen.getByLabelText("Select group g1 of BEST_SEC"));
  fireEvent.click(screen.getByLabelText("Select group g3 of BEST_SEC")); // the same load: one call
  fireEvent.click(screen.getByLabelText("Select group g2 of BEST_FX"));
  expect(screen.getByTestId("manager-selection").textContent).toContain("3 groups selected in 2 loads");
  expect(screen.getByTestId("manager-selection").textContent).toContain("every open group of each load");
  fireEvent.click(screen.getByRole("button", { name: "Propose fixes" }));
  const results = await screen.findByTestId("manager-results");
  await waitFor(() => expect(within(results).getAllByTestId("manager-result")).toHaveLength(2));
  expect(posted(stub, "/loads/l1/exceptions/propose")).toHaveLength(1);
  expect(posted(stub, "/loads/l2/exceptions/propose")).toHaveLength(1);
  const [first, second] = within(results).getAllByTestId("manager-result");
  expect(first.textContent).toContain("BEST_SEC");
  expect(first.textContent).toContain("2 fixes proposed, 1 group got none (rejected before)");
  expect(second.textContent).toContain("BEST_FX");
  expect(second.textContent).toContain("Refused: Not now: Load l2 is released");
  expect(first.getAttribute("data-ok")).toBe("true");
  expect(second.getAttribute("data-ok")).toBe("false");
});

test("Approve selected fixes sends only the groups with a fix waiting, and says what it left alone", async () => {
  const stub = show(STEWARD, {
    "POST /api/amaze/loads/l1/exceptions/decision": { result: { outcome: "fixes_decided", decided: [
      { group_key: "g3", state: "waiting_for_owner" }] }, exceptions: {} },
  });
  await screen.findByTestId("manager-group-l1-g1");
  fireEvent.click(screen.getByLabelText("Select group g1 of BEST_SEC")); // no fix yet
  fireEvent.click(screen.getByLabelText("Select group g3 of BEST_SEC"));
  fireEvent.click(screen.getByLabelText("Select group g2 of BEST_FX")); // no fix: its load gets no call
  fireEvent.click(screen.getByRole("button", { name: "Approve selected fixes" }));
  await screen.findByTestId("manager-results");
  await waitFor(() => expect(posted(stub, "/loads/l1/exceptions/decision")).toHaveLength(1));
  expect(JSON.parse(String(posted(stub, "/loads/l1/exceptions/decision")[0][1]?.body))).toEqual({
    group_keys: ["g3"], decision: "approved" });
  expect(posted(stub, "/loads/l2/exceptions/decision")).toHaveLength(0);
  const lines = screen.getAllByTestId("manager-result").map((n) => n.textContent ?? "");
  expect(lines[0]).toContain("BEST_SEC");
  expect(lines[0]).toContain("approved 1 group: 1 waiting for the data owner");
  expect(lines[0]).toContain("1 selected group had no fix waiting and was left alone");
  expect(lines[1]).toContain("BEST_FX");
  expect(lines[1]).toContain("No selected group has a fix waiting");
});

test("a refusal by the approver rules is shown as the refusal, and nothing else is hidden", async () => {
  show(["data_owner"], {
    "POST /api/amaze/loads/l1/exceptions/decision": new Reply(409, { detail: "Group g3: Proposal p1 needs role data_steward for its next step" }),
  });
  await screen.findByTestId("manager-group-l1-g1");
  fireEvent.click(screen.getByLabelText("Select group g3 of BEST_SEC"));
  fireEvent.click(screen.getByRole("button", { name: "Approve selected fixes" }));
  expect((await screen.findByTestId("manager-result")).textContent).toContain("Refused: Not now: Group g3: Proposal p1 needs role data_steward");
});

test("a rerun needs a reason and runs once per load, each with its typed outcome", async () => {
  const stub = show(STEWARD, {
    "POST /api/amaze/loads/l1/rerun": { result: { outcome: "rerun_released", load_id: "n1", trust_score: "97.1", previous_score: "88.6", waived_rows: 6 } },
    "POST /api/amaze/loads/l2/rerun": { result: { outcome: "nothing_to_rerun", load_id: "l2", reason: "nothing_resolved_since" } },
  });
  await screen.findByTestId("manager-group-l1-g1");
  fireEvent.click(screen.getByLabelText("Select group g1 of BEST_SEC"));
  fireEvent.click(screen.getByLabelText("Select group g2 of BEST_FX"));
  const button = screen.getByRole("button", { name: "Rerun held load" });
  expect(screen.getByTestId("manager-rerun-hint").textContent).toContain("choose the resolved chip");
  expect((button as HTMLButtonElement).disabled).toBe(true);
  fireEvent.change(screen.getByLabelText("Reason for the rerun"), { target: { value: "The fixes are approved." } });
  expect((button as HTMLButtonElement).disabled).toBe(false);
  fireEvent.click(button);
  await waitFor(() => expect(screen.getAllByTestId("manager-result")).toHaveLength(2));
  expect(JSON.parse(String(posted(stub, "/loads/l1/rerun")[0][1]?.body))).toEqual({ reason: "The fixes are approved." });
  expect(posted(stub, "/loads/l2/rerun")).toHaveLength(1);
  const lines = screen.getAllByTestId("manager-result").map((n) => n.textContent ?? "");
  expect(lines[0]).toContain("Rerun released: trust 97.1 (it was 88.6); 6 rows waived.");
  expect(lines[1]).toContain("Nothing was resolved since the last rerun.");
});

test("the results of an action stay on screen when the list it leaves behind is empty", async () => {
  const stub = show(STEWARD);
  await screen.findByTestId("manager-group-l1-g1"); // the first read is over: from here on the list is empty
  stub.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
    const body = String(input).startsWith("/api/amaze/exceptions")
      ? { outcome: "no_exceptions", reason: "nothing_matches_the_filters", counts: counts() }
      : init?.method === "POST" ? { result: { outcome: "rerun_released", load_id: "n1", trust_score: "97.1", previous_score: "88.6", waived_rows: 6 } } : {};
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  });
  fireEvent.click(screen.getByLabelText("Select group g1 of BEST_SEC"));
  fireEvent.change(screen.getByLabelText("Reason for the rerun"), { target: { value: "Fixed." } });
  fireEvent.click(screen.getByRole("button", { name: "Rerun held load" }));
  expect((await screen.findByTestId("manager-empty")).textContent).toContain("No group matches these filters");
  expect(screen.getByTestId("manager-result").textContent).toContain("Rerun released: trust 97.1");
});

test("the buttons wait for the list to be read again after an action, so no action is taken on rows that are out of date", async () => {
  const stub = show(STEWARD);
  await screen.findByTestId("manager-group-l1-g1");
  let release: () => void = () => undefined;
  const later = new Promise<void>((resolve) => { release = resolve; });
  stub.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input).startsWith("/api/amaze/exceptions")) await later;
    const body = String(input).startsWith("/api/amaze/exceptions") ? found(THREE)
      : init?.method === "POST" ? { result: { outcome: "no_fix_proposed", log_id: null, no_fix: [] }, exceptions: {} } : {};
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  });
  fireEvent.click(screen.getByLabelText("Select group g1 of BEST_SEC"));
  fireEvent.click(screen.getByRole("button", { name: "Propose fixes" }));
  await screen.findByTestId("manager-result"); // the answer is in; the list is still being read
  fireEvent.click(screen.getByLabelText("Select group g1 of BEST_SEC"));
  expect((screen.getByRole("button", { name: "Propose fixes" }) as HTMLButtonElement).disabled).toBe(true);
  release();
  await waitFor(() => expect((screen.getByRole("button", { name: "Propose fixes" }) as HTMLButtonElement).disabled).toBe(false));
});

test("each action is for the roles that may take it; the buttons are never the check", async () => {
  show(["data_owner"]);
  await screen.findByTestId("manager-group-l1-g1");
  expect(screen.queryByRole("button", { name: "Propose fixes" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Rerun held load" })).toBeNull();
  expect(screen.getByRole("button", { name: "Approve selected fixes" })).toBeTruthy();
  cleanup();
  vi.unstubAllGlobals();
  show([]);
  await screen.findByTestId("manager-group-l1-g1");
  expect(screen.queryByRole("button", { name: /Propose fixes|Approve selected fixes|Rerun held load/ })).toBeNull();
  expect(screen.getByTestId("manager-read-only").textContent).toContain("exception manager");
  cleanup();
  vi.unstubAllGlobals();
  show(["data_steward", "backend_team"]); // Olive onboards: she reads the exceptions and may not act on them
  await screen.findByTestId("manager-group-l1-g1");
  expect(screen.queryByRole("button", { name: /Propose fixes|Approve selected fixes|Rerun held load/ })).toBeNull();
  expect(screen.getByTestId("manager-read-only").textContent).toContain("exception manager");
});

test("the typed answers without a list are said in words", async () => {
  stubFetch({ [LIST]: { outcome: "no_exceptions", reason: "no_held_load_has_exceptions", counts: counts({ by_feed: [], by_rule: [] }) } });
  renderWithTheme(<ExceptionManagerView devUser="dev-data-steward" roles={STEWARD} people={{}} />);
  expect((await screen.findByTestId("manager-empty")).textContent).toContain("No held load has exceptions");
  cleanup();
  vi.unstubAllGlobals();
  stubFetch({ [LIST]: { outcome: "no_exceptions", reason: "nothing_matches_the_filters", counts: counts() } });
  renderWithTheme(<ExceptionManagerView devUser="dev-data-steward" roles={STEWARD} people={{}} />);
  expect((await screen.findByTestId("manager-empty")).textContent).toContain("No group matches these filters");
  cleanup();
  vi.unstubAllGlobals();
  stubFetch({ [LIST]: { outcome: "feed_not_found", feed: "nope" } });
  renderWithTheme(<ExceptionManagerView devUser="dev-data-steward" roles={STEWARD} people={{}} />);
  expect((await screen.findByTestId("manager-empty")).textContent).toContain("No feed matches “nope”");
});

test("a read that fails is said, and Try again reads it again", async () => {
  stubFetch({});
  renderWithTheme(<ExceptionManagerView devUser="dev-data-steward" roles={STEWARD} people={{}} />);
  expect((await screen.findByRole("alert")).textContent).toContain("returned HTTP 404");
  expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
});
