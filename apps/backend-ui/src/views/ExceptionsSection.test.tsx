import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { FEED_ID, renderWithTheme, stubFetch } from "../test/fixtures";
import ExceptionsSection from "./ExceptionsSection";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const FEED_PATH = `GET /api/amaze/feeds/${FEED_ID}/exceptions`;
const counts = (over = {}) => ({ load_id: "l1", received_at: "2026-11-24T08:00:00Z", status: "held", purpose: "scheduled",
  rows: 10, flagged_rows: 2, exceptions: 3, ...over });
const group = (over = {}) => ({ group_key: "g1", rule_key: "best_sales_not_negative", description: "Best sales is not negative.",
  elements: ["best_sales"], pattern: "-9.9", exceptions: 2, state: "open",
  samples: [{ row_number: 4, values: { best_sales: "-12.5", isin: "X" } }], ...over });
const view = (over = {}) => ({ load_id: "l1", feed_id: FEED_ID, status: "held", can_fix: true, rows: 10, flagged_rows: 2,
  exceptions: 3, total_groups: 1, limit: 50, offset: 0, groups: [group()], ...over });

test("nothing is shown for a feed whose loads have no exception", async () => {
  const fetchStub = stubFetch({ [FEED_PATH]: [counts({ exceptions: 0, flagged_rows: 0 })] });
  renderWithTheme(<ExceptionsSection feedId={FEED_ID} devUser="dev-operator" />);
  await waitFor(() => expect(fetchStub).toHaveBeenCalled());
  expect(screen.queryByTestId("section-exceptions")).toBeNull();
});

test("a held load's groups show the rule, the pattern, the count and sample rows of the rule's columns", async () => {
  stubFetch({ [FEED_PATH]: [counts()], "GET /api/amaze/loads/l1/exceptions?offset=0": view() });
  renderWithTheme(<ExceptionsSection feedId={FEED_ID} devUser="dev-operator" />);
  const row = await screen.findByTestId("exception-group-g1");
  expect(row.textContent).toContain("best_sales_not_negative");
  expect(row.textContent).toContain("-9.9");
  expect(row.textContent).toContain("row 4: best_sales=-12.5");
  expect(row.textContent).not.toContain("isin");
  expect(screen.getByTestId("exceptions-summary").textContent).toContain("3 exceptions in 2 of 10 rows, 1 groups");
  expect(screen.getByTestId("exceptions-summary").textContent).toContain("each group can take a fix");
});

const fix = (over = {}) => ({ proposal_id: "p1", kind: "exception_fix", action: "waive", reason: "Credits are real.",
  origin: "agent", author: null, status: "pending", approvals: 1, required_approver_roles: ["data_steward", "data_owner"],
  steps: [], ...over });

test("each group shows its fix, who made it and who decides next", async () => {
  stubFetch({ [FEED_PATH]: [counts()], "GET /api/amaze/loads/l1/exceptions?offset=0": view({ groups: [
    group({ state: "waiting_for_owner", fix: fix() }),
    group({ group_key: "g2", state: "fix_pending", fix: fix({ proposal_id: "p2", kind: "transformation", action: "transformation",
      origin: "manual", author: "dev-data-steward", approvals: 0, required_approver_roles: ["data_steward"], steps: [{ op: "trim" }] }) }),
  ] }) });
  renderWithTheme(<ExceptionsSection feedId={FEED_ID} devUser="dev-exceptions" roles={["exception_manager"]} />);
  const waived = await screen.findByTestId("exception-group-g1");
  expect(within(waived).getByTestId("exception-fix").textContent).toContain("Waive: Credits are real. (agent)");
  expect(within(waived).getByTestId("exception-fix").textContent).toContain("waits for the data owner");
  expect(within(screen.getByTestId("exception-group-g2")).getByTestId("exception-fix").textContent).toContain(
    "Transformation trim (added by dev-data-steward)");
});

test("a steward proposes fixes for the open groups", async () => {
  const fetchStub = stubFetch({ [FEED_PATH]: [counts()], "GET /api/amaze/loads/l1/exceptions?offset=0": view(),
    "POST /api/amaze/loads/l1/exceptions/propose": { result: { outcome: "fixes_proposed", log_id: "x", proposal_ids: ["p1"], no_fix: [] },
      exceptions: view({ groups: [group({ state: "fix_pending", fix: fix({ approvals: 0 }) })] }) } });
  renderWithTheme(<ExceptionsSection feedId={FEED_ID} devUser="dev-exceptions" roles={["exception_manager"]} />);
  fireEvent.click(await screen.findByRole("button", { name: "Propose fixes" }));
  await waitFor(() => expect(fetchStub.mock.calls.some(([u, i]) => String(u).endsWith("/exceptions/propose") && i?.method === "POST")).toBe(true));
  expect((await screen.findByTestId("exception-fix")).textContent).toContain("waits for the data steward");
});

test("a steward adds a fix by hand; a person without the role sees no button", async () => {
  const fetchStub = stubFetch({ [FEED_PATH]: [counts()], "GET /api/amaze/loads/l1/exceptions?offset=0": view(),
    "POST /api/amaze/loads/l1/exceptions/fixes": { proposal: {}, exceptions: view() } });
  const { unmount } = renderWithTheme(<ExceptionsSection feedId={FEED_ID} devUser="dev-exceptions" roles={["exception_manager"]} />);
  fireEvent.click(await screen.findByRole("button", { name: "Add a fix" }));
  fireEvent.change(screen.getByLabelText("Fix"), { target: { value: "refer" } });
  fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "Ask the provider." } });
  fireEvent.click(screen.getByRole("button", { name: "Add fix" }));
  await waitFor(() => expect(fetchStub.mock.calls.some(([u, i]) => String(u).endsWith("/exceptions/fixes")
    && String(i?.body).includes('"action":"refer"') && String(i?.body).includes('"group_key":"g1"'))).toBe(true));
  unmount();
  renderWithTheme(<ExceptionsSection feedId={FEED_ID} devUser="dev-data-owner" roles={["data_owner"]} />);
  await screen.findByTestId("exception-group-g1");
  expect(screen.queryByRole("button", { name: "Propose fixes" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Add a fix" })).toBeNull();
});

test("Olive, who onboards (data steward), reads the exceptions and may not propose, add or rerun", async () => {
  stubFetch({ [FEED_PATH]: [counts()], "GET /api/amaze/loads/l1/exceptions?offset=0": view() });
  renderWithTheme(<ExceptionsSection feedId={FEED_ID} devUser="dev-operator"
                                     roles={["backend_team", "data_owner", "data_steward", "checker", "glossary_owner"]} />);
  await screen.findByTestId("exception-group-g1");
  for (const name of ["Propose fixes", "Add a fix", "Rerun this load"]) expect(screen.queryByRole("button", { name }), name).toBeNull();
  expect(screen.getByTestId("exceptions-read-only").textContent).toMatch(/exception manager/i);
});

test("selected groups are decided in bulk; a rejection needs a note", async () => {
  const fetchStub = stubFetch({ [FEED_PATH]: [counts()], "GET /api/amaze/loads/l1/exceptions?offset=0": view({ groups: [
    group({ state: "fix_pending", fix: fix({ approvals: 0 }) }), group({ group_key: "g2", rule_key: "other", fix: null })] }),
    "POST /api/amaze/loads/l1/exceptions/decision": { result: { outcome: "fixes_decided" }, exceptions: view() } });
  renderWithTheme(<ExceptionsSection feedId={FEED_ID} devUser="dev-exceptions" roles={["exception_manager"]} />);
  await screen.findByTestId("exception-group-g1");
  expect(screen.queryByLabelText("Select group g2")).toBeNull();  // no fix to decide yet
  const approve = screen.getByRole("button", { name: "Approve selected" }) as HTMLButtonElement;
  expect(approve.disabled).toBe(true);
  fireEvent.click(screen.getByLabelText("Select group g1"));
  expect(approve.disabled).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "Reject selected" }));
  const confirm = screen.getByRole("button", { name: "Confirm rejection" }) as HTMLButtonElement;
  expect(confirm.disabled).toBe(true);
  fireEvent.click(approve);
  await waitFor(() => expect(fetchStub.mock.calls.some(([u, i]) => String(u).endsWith("/exceptions/decision")
    && String(i?.body).includes('"group_keys":["g1"]') && String(i?.body).includes('"decision":"approved"'))).toBe(true));
});

test("a held load is rerun with a reason; the typed result is said in words", async () => {
  const fetchStub = stubFetch({ [FEED_PATH]: [counts()], "GET /api/amaze/loads/l1/exceptions?offset=0": view(),
    "POST /api/amaze/loads/l1/rerun": { result: { outcome: "rerun_still_held", load_id: "l2", trust_score: "83.3",
      previous_score: "50.0", open_groups: 1 } } });
  renderWithTheme(<ExceptionsSection feedId={FEED_ID} devUser="dev-exceptions" roles={["exception_manager"]} />);
  await screen.findByTestId("exception-group-g1");
  const rerun = screen.getByRole("button", { name: "Rerun this load" }) as HTMLButtonElement;
  expect(rerun.disabled).toBe(true);  // a reason first
  fireEvent.change(screen.getByLabelText("Reason for the rerun"), { target: { value: "Waived." } });
  fireEvent.click(rerun);
  await waitFor(() => expect(fetchStub.mock.calls.some(([u, i]) => String(u).endsWith("/loads/l1/rerun")
    && String(i?.body).includes('"reason":"Waived."'))).toBe(true));
  const said = await screen.findByTestId("rerun-result");
  expect(said.textContent).toContain("still held");
  expect(said.textContent).toContain("83.3");
  expect(said.textContent).toContain("50.0");
});

test("a rerun that needs the owner's go-live says so", async () => {
  stubFetch({ [FEED_PATH]: [counts()], "GET /api/amaze/loads/l1/exceptions?offset=0": view(),
    "POST /api/amaze/loads/l1/rerun": { result: { outcome: "rerun_needs_go_live", load_id: "l1", detail: "The owner approves a go-live." } } });
  renderWithTheme(<ExceptionsSection feedId={FEED_ID} devUser="dev-exceptions" roles={["exception_manager"]} />);
  await screen.findByTestId("exception-group-g1");
  fireEvent.change(screen.getByLabelText("Reason for the rerun"), { target: { value: "Trimmed." } });
  fireEvent.click(screen.getByRole("button", { name: "Rerun this load" }));
  expect((await screen.findByTestId("rerun-result")).textContent).toContain("needs the data owner's go-live");
});

test("phase 7.24: the feed page's own section, end to end: Propose fixes, Approve selected, Rerun, in that order, on one load", async () => {
  let state = "open";
  const answer = () => view({ groups: [group({ state, fix: state === "open" ? undefined
    : fix({ approvals: state === "fix_pending" ? 0 : 2, status: state === "fix_pending" ? "pending" : "approved" }) })] });
  const stub = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    let body: unknown = { detail: `not stubbed: ${method} ${url}` };
    if (url === `/api/amaze/feeds/${FEED_ID}/exceptions`) body = [counts()];
    else if (method === "GET" && url.startsWith("/api/amaze/loads/l1/exceptions")) body = answer();
    else if (url.endsWith("/exceptions/propose")) { state = "fix_pending"; body = { result: { outcome: "fixes_proposed", log_id: "x", proposal_ids: ["p1"], no_fix: [] }, exceptions: answer() }; }
    else if (url.endsWith("/exceptions/decision")) { state = "waived"; body = { result: { outcome: "fixes_decided", decided: [] }, exceptions: answer() }; }
    else if (url.endsWith("/rerun")) body = { result: { outcome: "rerun_released", load_id: "n1", trust_score: "97.1", previous_score: "88.6", waived_rows: 6 } };
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  });
  vi.stubGlobal("fetch", stub);
  renderWithTheme(<ExceptionsSection feedId={FEED_ID} devUser="dev-exceptions" roles={["exception_manager", "data_owner"]} />);
  fireEvent.click(await screen.findByRole("button", { name: "Propose fixes" }));
  expect((await screen.findByTestId("exceptions-message")).textContent).toContain("Nothing changes until people decide them");
  fireEvent.click(await screen.findByLabelText("Select group g1"));
  fireEvent.click(screen.getByRole("button", { name: "Approve selected" }));
  await waitFor(() => expect(screen.getByTestId("exceptions-message").textContent).toContain("Approved for 1 group(s)"));
  fireEvent.change(screen.getByLabelText("Reason for the rerun"), { target: { value: "The fixes are approved." } });
  fireEvent.click(screen.getByRole("button", { name: "Rerun this load" }));
  expect((await screen.findByTestId("rerun-result")).textContent).toContain("Rerun released: trust 97.1 (it was 88.6); 6 rows waived");
  const posts = stub.mock.calls.filter(([, i]) => i?.method === "POST").map(([u]) => String(u).replace("/api/amaze/loads/l1", ""));
  expect(posts).toEqual(["/exceptions/propose", "/exceptions/decision", "/rerun"]);
});

test("a held group has a Raise defect button whose source is the feed, the rule and the pattern; a released load's has none", async () => {
  const stub = stubFetch({ [FEED_PATH]: [counts()], "GET /api/amaze/loads/l1/exceptions?offset=0": view(),
    "POST /api/amaze/defects": { outcome: "already_open", defect_id: "d1", number: "DEF-0004", status: "assigned" } });
  renderWithTheme(<ExceptionsSection feedId={FEED_ID} devUser="dev-operator" />);
  const row = await screen.findByTestId("exception-group-g1");
  fireEvent.click(within(row).getByRole("button", { name: "Raise defect" }));
  fireEvent.click(screen.getByRole("button", { name: "Raise" }));
  expect((await screen.findByRole("status")).textContent).toContain("DEF-0004 is already open");
  const call = stub.mock.calls.find(([u]) => String(u) === "/api/amaze/defects")!;
  expect(JSON.parse(String(call[1]!.body))).toMatchObject({
    source_kind: "exception_group", source_ref: `${FEED_ID}|best_sales_not_negative|-9.9`,
    title: "best_sales_not_negative flags 2 rows (pattern -9.9)", description: "Best sales is not negative." });
});

test("a released load's groups have no Raise defect button", async () => {
  stubFetch({ [FEED_PATH]: [counts({ status: "released" })],
              "GET /api/amaze/loads/l1/exceptions?offset=0": view({ status: "released", can_fix: false }) });
  renderWithTheme(<ExceptionsSection feedId={FEED_ID} devUser="dev-operator" />);
  await screen.findByTestId("exception-group-g1");
  expect(screen.queryByRole("button", { name: "Raise defect" })).toBeNull();
});

test("a released load's groups are for information only", async () => {
  stubFetch({ [FEED_PATH]: [counts({ status: "released" })],
              "GET /api/amaze/loads/l1/exceptions?offset=0": view({ status: "released", can_fix: false }) });
  renderWithTheme(<ExceptionsSection feedId={FEED_ID} devUser="dev-operator" />);
  expect((await screen.findByTestId("exceptions-summary")).textContent).toContain("for information only");
});
