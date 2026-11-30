import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { FEED_ID, Reply, renderWithTheme, stubFetch } from "../test/fixtures";
import DriftSection from "./DriftSection";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const PATH = `GET /api/amaze/feeds/${FEED_ID}/drift`;
const action = (over = {}) => ({ proposal_id: "p1", action: "map_new_column", columns: ["BEST_FCF"], params: {}, applied_by: "agent",
  reason: "BEST_FCF is new in the delivery.", origin: "rule", status: "pending", ...over });
const drift = (actions = [action()]) => ({
  load_id: "l1", actions,
  report: { new_columns: ["BEST_FCF"], missing_columns: [], order_changed: true, order_before: [], order_after: [],
            type_changes: [], rule_rises: [{ rule_key: "px_present", was: 0.01, now: 0.1 }] } });

test("nothing is shown for a feed whose deliveries never drifted", async () => {
  const fetchStub = stubFetch({ [PATH]: { load_id: null, report: drift().report, actions: [] } });
  renderWithTheme(<DriftSection feedId={FEED_ID} devUser="dev-operator" canAct />);
  await waitFor(() => expect(fetchStub).toHaveBeenCalled());
  expect(screen.queryByTestId("drift")).toBeNull();
});

test("the report says what changed, the order as information only, and each action says who does it", async () => {
  stubFetch({ [PATH]: drift([action(), action({ proposal_id: "p2", action: "add_rule", applied_by: "manual", origin: "manual" })]) });
  renderWithTheme(<DriftSection feedId={FEED_ID} devUser="dev-operator" canAct />);
  const report = await screen.findByTestId("drift-report");
  expect(report.textContent).toContain("New columns: BEST_FCF");
  expect(report.textContent).toContain("information only");
  expect(report.textContent).toContain("px_present (1.0% to 10.0%)");
  expect(screen.getByTestId("drift-action-p1").textContent).toContain("Agent applies, proposed by rules");
  expect(screen.getByTestId("drift-action-p2").textContent).toContain("I'll do it, added by hand");
});

test("Select approves the action; Reject needs a reason", async () => {
  const fetchStub = stubFetch({ [PATH]: drift(), "POST /api/amaze/proposals/p1/decision": { proposal: {} } });
  renderWithTheme(<DriftSection feedId={FEED_ID} devUser="dev-operator" canAct />);
  await screen.findByTestId("drift-action-p1");
  fireEvent.click(screen.getByRole("button", { name: "Select" }));
  await waitFor(() => expect(fetchStub.mock.calls.some(([u, i]) => String(u).endsWith("/p1/decision") && String(i?.body).includes("approved"))).toBe(true));
  fireEvent.click(screen.getByRole("button", { name: "Reject" }));
  const confirm = screen.getByRole("button", { name: "Confirm" }) as HTMLButtonElement;
  expect(confirm.disabled).toBe(true);
  fireEvent.change(screen.getByLabelText("Why it is rejected"), { target: { value: "Not needed." } });
  expect(confirm.disabled).toBe(false);
});

test("a person adds an action; the API's refusal is shown", async () => {
  stubFetch({ [PATH]: drift(), [`POST /api/amaze/feeds/${FEED_ID}/drift/actions`]: new Reply(422, { detail: "The file has no column 'x'" }) });
  renderWithTheme(<DriftSection feedId={FEED_ID} devUser="dev-operator" canAct />);
  await screen.findByTestId("drift-action-p1");
  fireEvent.click(screen.getByRole("button", { name: "Add action" }));
  fireEvent.change(screen.getByLabelText("Column"), { target: { value: "x" } });
  fireEvent.change(screen.getByLabelText("Why"), { target: { value: "Check it." } });
  fireEvent.click(screen.getByRole("button", { name: "Add item" }));
  expect((await screen.findByRole("alert")).textContent).toContain("no column");
});

test("without the right to act there are no buttons", async () => {
  stubFetch({ [PATH]: drift() });
  renderWithTheme(<DriftSection feedId={FEED_ID} devUser="dev-requester" canAct={false} />);
  await screen.findByTestId("drift-action-p1");
  // phase 7.25: raising a defect is open to every backend role, so only the decision buttons are gone
  expect(screen.queryByRole("button", { name: /^(Select|Reject|Add action)$/ })).toBeNull();
  expect(screen.getByRole("button", { name: "Raise defect: new column BEST_FCF" })).toBeTruthy();
});

test("a finding that is a problem has a Raise defect button with the finding's ref, and a changed order has none", async () => {
  const stub = stubFetch({ [PATH]: drift(), "POST /api/amaze/defects": { outcome: "raised", told: [], defect: {
    id: "d1", number: "DEF-0001", severity: "low" } } });
  renderWithTheme(<DriftSection feedId={FEED_ID} devUser="dev-operator" canAct />);
  await screen.findByTestId("drift-action-p1");
  const buttons = screen.getByTestId("drift-defects").querySelectorAll("button");
  expect([...buttons].map((b) => b.textContent)).toEqual([
    "Raise defect: new column BEST_FCF", "Raise defect: rule px_present flags more rows"]);
  fireEvent.click(screen.getByRole("button", { name: "Raise defect: new column BEST_FCF" }));
  fireEvent.click(screen.getByRole("button", { name: "Raise" }));
  await screen.findByText(/Raised/);
  const call = stub.mock.calls.find(([u]) => String(u) === "/api/amaze/defects")!;
  expect(JSON.parse(String(call[1]!.body))).toMatchObject({
    source_kind: "drift_finding", source_ref: `${FEED_ID}|new_column|BEST_FCF`, title: "BEST_FCF is a new column in the delivery" });
});
