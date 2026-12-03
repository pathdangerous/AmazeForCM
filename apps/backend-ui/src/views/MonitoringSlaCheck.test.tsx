import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { renderWithTheme, stubFetch } from "../test/fixtures";
import MonitoringView from "./MonitoringView";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Phase 7.31, T3: "Check SLAs now" on Monitoring, for the exception manager only. It runs the job's own check and reads again.
const SHOWN = {
  outcome: "monitoring_shown", date: new Date().toISOString().slice(0, 10), is_today: true, as_of: "2026-12-04T12:00:00Z",
  counts: { red: 0, amber: 0, green: 0 }, rows: [], alerts: [], history_note: null,
};
const CHECKED = { outcome: "sla_checked", now: "2026-12-04T12:00:00Z", feeds: 2, opened: 1, sent: 2, closed: 1, arrived_not_loaded: 0 };

function show(roles: string[]) {
  const stub = stubFetch({ "GET /api/amaze/monitoring": SHOWN, "POST /api/amaze/sla/check": CHECKED });
  renderWithTheme(<MonitoringView devUser="dev-exceptions" people={{}} roles={roles} />);
  return stub;
}

test("the exception manager presses Check SLAs now: the check runs, its counts are said in words, and the page reads again", async () => {
  const stub = show(["exception_manager", "operations"]);
  const button = await screen.findByTestId("sla-check-now");
  expect(button.textContent).toBe("Check SLAs now");
  const reads = () => stub.mock.calls.filter(([u]) => String(u).startsWith("/api/amaze/monitoring")).length;
  const before = reads();
  fireEvent.click(button);
  expect((await screen.findByTestId("sla-check-result")).textContent).toBe(
    "SLA check: 1 breach opened, 2 levels sent, 1 closed (2 feeds with an SLA).");
  expect(stub.mock.calls.some(([u, init]) => String(u) === "/api/amaze/sla/check" && init?.method === "POST")).toBe(true);
  await waitFor(() => expect(reads()).toBeGreaterThan(before));
});

test("anyone else does not see the button", async () => {
  show(["backend_team", "data_owner"]);
  await screen.findByTestId("monitoring-empty");
  expect(screen.queryByTestId("sla-check-now")).toBeNull();
});
