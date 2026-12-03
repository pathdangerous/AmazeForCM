import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { renderWithTheme, stubFetch } from "../test/fixtures";
import MonitoringView from "./MonitoringView";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

// Phase 7.24: Monitoring. A stubbed API; the page only reads.
const TODAY = new Date().toISOString().slice(0, 10);
const PAST = "2026-11-28";
const row = (over = {}) => ({
  feed_id: "f1", feed_code: "BEST_SEC", feed_name: "Best security master", owner_id: "dev-data-owner", product_code: "best_sec",
  schedule_kind: "recurring", schedule: "Daily at 06:30 UTC, 120 min wait period",
  delivery: { status: "on_time", late_minutes: null, due_at: "2026-11-30T06:30:00Z", received_at: "2026-11-30T06:45:00Z",
              load_id: "l1", unexpected_loads: 0 },
  last_load: { load_id: "l1", status: "released", received_at: "2026-11-30T06:45:00Z", trust_score: 100, rows: 10, flagged_rows: 0 },
  held_loads: 0, open_exception_groups: 0, open_drift_findings: 0, breaking_drift: false,
  pipeline: { outcome: "passed", at: "2026-11-29T10:00:00Z", run_by: "dev-operator" }, next_expected: "2026-12-01T06:30:00Z",
  consumers: 2, severity: "green", reasons: [], ...over,
});
const RED = row({ feed_id: "f2", feed_code: "BEST_FX", owner_id: "dev-other-owner", severity: "red", reasons: ["Delivery missing", "Latest load held"],
  delivery: { status: "missing", late_minutes: null, due_at: "2026-11-30T06:30:00Z", received_at: null, load_id: null, unexpected_loads: 0 },
  last_load: { load_id: "l2", status: "held", received_at: "2026-11-29T06:45:00Z", trust_score: 50, rows: 10, flagged_rows: 5 },
  held_loads: 1, open_exception_groups: 3, open_drift_findings: 2, breaking_drift: true,
  pipeline: { outcome: "failed_at_sql_parse", at: "2026-11-29T10:00:00Z", run_by: "dev-operator" } });
const AMBER = row({ feed_id: "f3", feed_code: "BEST_PX", severity: "amber", reasons: ["Delivery late by 90 minutes"], schedule_kind: "one_time",
  delivery: { status: "late", late_minutes: 90, due_at: "2026-11-30T06:30:00Z", received_at: "2026-11-30T10:00:00Z", load_id: "l3", unexpected_loads: 0 } });
const ALERTS = [
  { at: "2026-11-30T09:00:00Z", kind: "delivery_missing", feed_id: "f2", feed_code: "BEST_FX", severity: null,
    text: "Delivery missing: BEST_FX, due 2026-11-30 06:30 UTC" },
  { at: "2026-11-29T06:45:00Z", kind: "load_held", feed_id: "f2", feed_code: "BEST_FX", severity: null,
    text: "Load held: BEST_FX, trust score 50.0 is below the release threshold" },
  { at: "2026-11-28T12:00:00Z", kind: "impact", feed_id: "f1", feed_code: "BEST_SEC", severity: "changed", text: "BEST_DPS in best_sec changed type." },
];
const shown = (rows: unknown[], over = {}) => ({
  outcome: "monitoring_shown", date: TODAY, is_today: true, as_of: "2026-11-30T12:00:00Z",
  counts: { red: rows.filter((r) => (r as { severity: string }).severity === "red").length,
            amber: rows.filter((r) => (r as { severity: string }).severity === "amber").length,
            green: rows.filter((r) => (r as { severity: string }).severity === "green").length },
  rows, alerts: ALERTS, history_note: null, ...over,
});
const NOW = "GET /api/amaze/monitoring";
const THREE = [RED, AMBER, row()];
const PEOPLE = { "dev-data-owner": "Devon Owner", "dev-other-owner": "Olive Other" };

function show(routes = {}, props = {}) {
  const stub = stubFetch({ [NOW]: shown(THREE), ...routes });
  renderWithTheme(<MonitoringView devUser="dev-backend-team" people={PEOPLE} {...props} />);
  return stub;
}
const calls = (stub: ReturnType<typeof stubFetch>) => stub.mock.calls.filter(([u]) => String(u).startsWith("/api/amaze/monitoring")).length;

test("the counts are chips with words, and the rows come red, amber, green with their reasons in words", async () => {
  show();
  expect((await screen.findByTestId("count-red")).textContent).toBe("Red 1");
  expect(screen.getByTestId("count-amber").textContent).toBe("Amber 1");
  expect(screen.getByTestId("count-green").textContent).toBe("Green 1");
  const rows = screen.getAllByTestId(/^monitoring-row-/);
  expect(rows.map((r) => r.getAttribute("data-testid"))).toEqual(["monitoring-row-BEST_FX", "monitoring-row-BEST_PX", "monitoring-row-BEST_SEC"]);
  const red = within(rows[0]);
  expect(red.getByTestId("severity").textContent).toContain("Red");
  expect(red.getByTestId("severity").getAttribute("style")).toContain("var(--amz-sev-red)");
  expect(rows[0].textContent).toContain("Delivery missing");
  expect(rows[0].textContent).toContain("Latest load held");
  expect(within(rows[1]).getByTestId("severity").getAttribute("style")).toContain("var(--amz-sev-amber)");
  expect(within(rows[2]).getByTestId("severity").getAttribute("style")).toContain("var(--amz-sev-green)");
  expect(within(rows[2]).getByTestId("severity").textContent).toContain("Green");
});

test("each cell says its status in words with a fill, and links to the feed page section it comes from", async () => {
  show();
  const fx = await screen.findByTestId("monitoring-row-BEST_FX");
  const href = (testid: string) => within(fx).getByTestId(testid).querySelector("a")?.getAttribute("href");
  expect(within(fx).getByTestId("delivery").textContent).toContain("missing");
  expect(within(fx).getByTestId("delivery").getAttribute("style")).toContain("var(--amz-dlv-missing)");
  expect(href("delivery")).toBe("#/feed/f2/deliveries");
  expect(within(fx).getByTestId("last-load").textContent).toContain("held");
  expect(within(fx).getByTestId("last-load").textContent).toContain("trust 50");
  expect(href("last-load")).toBe("#/feed/f2/loads");
  expect(within(fx).getByTestId("held-loads").textContent).toContain("1");
  expect(href("held-loads")).toBe("#/feed/f2/loads");
  expect(within(fx).getByTestId("open-exceptions").textContent).toContain("3");
  expect(href("open-exceptions")).toBe("#/feed/f2/exceptions");
  expect(within(fx).getByTestId("open-drift").textContent).toContain("2");
  expect(within(fx).getByTestId("open-drift").textContent).toContain("breaking");
  expect(href("open-drift")).toBe("#/feed/f2/drift");
  expect(within(fx).getByTestId("pipeline").textContent).toContain("failed at sql parse");
  expect(href("pipeline")).toBe("#/feed/f2/code");
  expect(href("consumers")).toBe("#/feed/f2/impact");
  const px = screen.getByTestId("monitoring-row-BEST_PX");
  expect(within(px).getByTestId("delivery").textContent).toContain("late 90 min");
  expect(within(px).getByTestId("delivery").getAttribute("style")).toContain("var(--amz-dlv-late)");
  expect(within(px).getByTestId("schedule").textContent).toContain("one-time");
  expect(within(screen.getByTestId("monitoring-row-BEST_SEC")).getByTestId("delivery").textContent).toContain("on time");
});

test("the filters narrow the rows by status, owner and schedule kind; a chip is the status filter", async () => {
  show();
  await screen.findByTestId("monitoring-row-BEST_FX");
  fireEvent.click(screen.getByTestId("count-amber"));
  expect(screen.getAllByTestId(/^monitoring-row-/).map((r) => r.getAttribute("data-testid"))).toEqual(["monitoring-row-BEST_PX"]);
  expect(screen.getByTestId("count-amber").getAttribute("aria-pressed")).toBe("true");
  fireEvent.click(screen.getByTestId("count-amber")); // pressed again: off
  expect(screen.getAllByTestId(/^monitoring-row-/)).toHaveLength(3);
  fireEvent.change(screen.getByLabelText("Owner"), { target: { value: "dev-other-owner" } });
  expect(screen.getAllByTestId(/^monitoring-row-/).map((r) => r.getAttribute("data-testid"))).toEqual(["monitoring-row-BEST_FX"]);
  fireEvent.change(screen.getByLabelText("Owner"), { target: { value: "" } });
  fireEvent.change(screen.getByLabelText("Schedule"), { target: { value: "one_time" } });
  expect(screen.getAllByTestId(/^monitoring-row-/).map((r) => r.getAttribute("data-testid"))).toEqual(["monitoring-row-BEST_PX"]);
  fireEvent.change(screen.getByLabelText("Status"), { target: { value: "red" } });
  expect(screen.getByTestId("monitoring-empty").textContent).toContain("No feed matches these filters");
});

const SEV0 = { critical: 0, high: 0, medium: 0, low: 0 };

test("open defects are a column with their words, a link to the feed's Defects tab, and a total above the table (7.25)", async () => {
  show({ [NOW]: shown([row({ open_defects: { by_severity: { ...SEV0, critical: 1, low: 1 }, total: 2, overdue: 1 } }),
                        row({ feed_id: "f9", feed_code: "BEST_NONE" })],
                      { defects: { by_severity: { ...SEV0, critical: 1, low: 1 }, total: 2, overdue: 1 } }) });
  const first = await screen.findByTestId("monitoring-row-BEST_SEC");
  const cell = within(first).getByTestId("open-defects");
  expect(cell.textContent).toBe("2 (1 critical, 1 low), 1 overdue");
  expect((cell.querySelector("a") as HTMLAnchorElement).getAttribute("href")).toBe("#/feed/f1/defects");
  expect(within(screen.getByTestId("monitoring-row-BEST_NONE")).getByTestId("open-defects").textContent).toBe("none");
  const strip = screen.getByTestId("monitoring-defects");
  expect(strip.textContent).toContain("Open defects: 2 (1 critical, 1 low), 1 overdue");
  expect((within(strip).getByRole("link") as HTMLAnchorElement).getAttribute("href")).toBe("#/defects");
});

test("an answer from before 7.25 has no defects strip and its rows say none", async () => {
  show();
  await screen.findByTestId("count-red");
  expect(screen.queryByTestId("monitoring-defects")).toBeNull();
  expect(within(screen.getByTestId("monitoring-row-BEST_FX")).getByTestId("open-defects").textContent).toBe("none");
});

test("the owner is shown by name", async () => {
  show();
  expect((await screen.findByTestId("monitoring-row-BEST_FX")).textContent).toContain("Olive Other");
});

test("a past date reads that day, says what is as of then, and turns auto-refresh off", async () => {
  const stub = show({ [`${NOW}?date=${PAST}`]: shown([row({ feed_code: "BEST_OLD", feed_id: "f9" })], {
    date: PAST, is_today: false, history_note: "Deliveries, loads, held loads and pipeline runs are as they were at the end of this day; fix decisions and drift findings are shown as they stand now." }) });
  await screen.findByTestId("monitoring-row-BEST_FX");
  expect((screen.getByLabelText("Date") as HTMLInputElement).max).toBe(TODAY);
  fireEvent.change(screen.getByLabelText("Date"), { target: { value: PAST } });
  expect(await screen.findByTestId("monitoring-row-BEST_OLD")).toBeTruthy();
  expect(stub.mock.calls.some(([u]) => String(u) === `/api/amaze/monitoring?date=${PAST}`)).toBe(true);
  expect(screen.getByTestId("monitoring-history-note").textContent).toContain("as they stand now");
  expect((screen.getByRole("button", { name: /auto-refresh/i }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Today" }));
  expect(await screen.findByTestId("monitoring-row-BEST_FX")).toBeTruthy();
  expect(screen.queryByTestId("monitoring-history-note")).toBeNull();
});

test("it reads again by itself, and Pause stops it until Resume", async () => {
  const stub = show({}, { refreshMs: 40 });
  await screen.findByTestId("monitoring-row-BEST_FX");
  await waitFor(() => expect(calls(stub)).toBeGreaterThanOrEqual(3));
  fireEvent.click(screen.getByRole("button", { name: "Pause auto-refresh" }));
  expect(screen.getByRole("button", { name: "Resume auto-refresh" }).getAttribute("aria-pressed")).toBe("true");
  await new Promise((r) => setTimeout(r, 60)); // an in-flight read may land
  const paused = calls(stub);
  await new Promise((r) => setTimeout(r, 200));
  expect(calls(stub)).toBe(paused);
  fireEvent.click(screen.getByRole("button", { name: "Resume auto-refresh" }));
  await waitFor(() => expect(calls(stub)).toBeGreaterThan(paused));
});

test("a refresh that fails keeps the last rows and says so", async () => {
  let n = 0;
  const stub = stubFetch({});
  stub.mockImplementation(async () => {
    n += 1;
    return n === 1 ? new Response(JSON.stringify(shown(THREE)), { status: 200, headers: { "Content-Type": "application/json" } })
      : new Response(JSON.stringify({ detail: "down" }), { status: 500, headers: { "Content-Type": "application/json" } });
  });
  renderWithTheme(<MonitoringView devUser="dev-backend-team" people={PEOPLE} refreshMs={40} />);
  await screen.findByTestId("monitoring-row-BEST_FX");
  expect((await screen.findByRole("alert")).textContent).toContain("last rows");
  expect(screen.getByTestId("monitoring-row-BEST_FX")).toBeTruthy();
});

test("the typed answers without rows are said in words", async () => {
  stubFetch({ [NOW]: { outcome: "no_registered_feeds" } });
  renderWithTheme(<MonitoringView devUser="dev-backend-team" people={{}} />);
  expect((await screen.findByTestId("monitoring-empty")).textContent).toContain("No feed is registered yet");
  cleanup();
  vi.unstubAllGlobals();
  stubFetch({ [NOW]: { outcome: "date_in_future", date: "2027-01-01", today: TODAY } });
  renderWithTheme(<MonitoringView devUser="dev-backend-team" people={{}} />);
  expect((await screen.findByTestId("monitoring-empty")).textContent).toContain("1 Jan 2027 is in the future");
});

test("the recent alerts show their time, their feed and what happened", async () => {
  show();
  const panel = await screen.findByTestId("monitoring-alerts");
  const items = within(panel).getAllByTestId("monitoring-alert");
  expect(items).toHaveLength(3);
  expect(items[0].textContent).toContain("30 Nov 2026");
  expect(items[0].textContent).toContain("Delivery missing");
  expect(items[0].textContent).toContain("due 2026-11-30 06:30 UTC");
  expect(items[1].textContent).toContain("Load held");
  expect(items[2].textContent).toContain("Impact");
  expect(items[2].textContent).toContain("BEST_DPS in best_sec changed type.");
  expect(within(items[0]).getByRole("link", { name: "BEST_FX" }).getAttribute("href")).toBe("#/feed/f2");
});

test("a read that fails at the start is said, with Try again", async () => {
  stubFetch({});
  renderWithTheme(<MonitoringView devUser="dev-backend-team" people={{}} />);
  expect((await screen.findByRole("alert")).textContent).toContain("returned HTTP 404");
  expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
});
