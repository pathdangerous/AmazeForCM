import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { renderWithTheme, stubFetch } from "../test/fixtures";
import ReportsView from "./ReportsView";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const ID = "00000000-0000-4000-8000-0000000000e1";
const row = (over = {}) => ({ id: ID, created_at: "2026-11-03T06:00:00Z", kind: "daily", subject_id: "dev-data-owner",
  subject_role: "data_owner", period_start: "2026-11-02", period_end: "2026-11-03", version: 1, narrative_status: "written",
  generated_by: "job", ...over });
const numbers = (over = {}) => ({ subject_id: "dev-data-owner", subject_role: "data_owner",
  period: { kind: "daily", start: "2026-11-02", end: "2026-11-03" },
  totals: { feeds: 1, loads: 2, released: 1, held: 1, failed: 0, quarantined: 0, rows: 20, flagged_rows: 4, waived_rows: 2,
    average_trust_score: "80.0" },
  feeds: [{ feed_id: "f1", feed_code: "syn_security_master", loads: 2, released: 1, held: 1, failed: 0, quarantined: 0, rows: 20,
    flagged_rows: 4, waived_rows: 2, average_trust_score: "80.0", open_now: 2, waiting_for_owner: 1, resolved_by_agent: 3,
    resolved_by_hand: 1, waivers: 1, referred_groups: 1, reruns_released: 1, reruns_still_held: 0, drift_events: 1, patterns: 1 }],
  exceptions: { open_now: 2, waiting_for_owner: 1, resolved_by_agent: 3, resolved_by_hand: 1 }, waivers: 1,
  reruns: { released: 1, still_held: 0 }, drift_events: 1,
  patterns: [{ feed_id: "f1", feed_code: "syn_security_master", rule_key: "best_sales_not_negative", dimension: "weekday",
    value: "Monday", failing_loads: 3, loads_in_window: 4, evidence: [
      { load_id: "l1", received_on: "2026-10-12", provider_date: null, flagged_rows: 2 },
      { load_id: "l2", received_on: "2026-10-19", provider_date: null, flagged_rows: 2 },
      { load_id: "l3", received_on: "2026-10-26", provider_date: null, flagged_rows: 1 }] }],
  referred_groups: [{ feed_id: "f1", feed_code: "syn_security_master", rule_key: "best_sales_not_negative", pattern: "-9.9",
    load_id: "l1", reason: "Ask the provider.", decided_by: "dev-data-steward", referred_at: "2026-11-02T10:00:00Z" }],
  decisions: null, ...over });
const report = (over = {}) => ({ ...row(), numbers: numbers(), numbers_sha256: "ab".repeat(32),
  narrative: "Between 2026-11-02 and 2026-11-03: 2 loads, 1 released, 1 held.", narrative_note: null, narrative_log_id: "log-1", ...over });

const LIST = "GET /api/amaze/reports";

test("the list shows my reports, newest first, with their version and who made them", async () => {
  stubFetch({ [LIST]: [row({ version: 2, generated_by: "dev-operator" }), row({ id: "r2", kind: "monthly", period_start: "2026-10-01",
    period_end: "2026-11-01", narrative_status: "none" })] });
  renderWithTheme(<ReportsView devUser="dev-data-owner" roles={["data_owner"]} reportId={null} />);
  const rows = await screen.findAllByTestId("report-row");
  expect(rows).toHaveLength(2);
  expect(rows[0].textContent).toContain("2026-11-02");
  expect(rows[0].textContent).toContain("version 2");
  expect(rows[0].textContent).toContain("dev-operator");
  expect(rows[1].textContent).toContain("Monthly");
  expect(rows[1].textContent).toContain("no narrative");
});

test("a report shows its narrative apart from its numbers, and every number as the API gave it", async () => {
  stubFetch({ [`GET /api/amaze/reports/${ID}`]: report() });
  renderWithTheme(<ReportsView devUser="dev-data-owner" roles={["data_owner"]} reportId={ID} />);
  const narrative = await screen.findByTestId("report-narrative");
  expect(narrative.textContent).toContain("2 loads, 1 released, 1 held");
  expect(narrative.textContent).toContain("separate from the numbers");
  const totals = screen.getByTestId("report-totals").textContent ?? "";
  expect(totals).toContain("Loads2");
  expect(totals).toContain("Held1");
  expect(totals).toContain("Average trust score80.0");
  expect(totals).toContain("Waived rows2");
  expect(screen.getByTestId("report-feeds").textContent).toContain("syn_security_master");
  expect(screen.getByTestId("report-exceptions").textContent).toContain("3 resolved by agent proposals, 1 by hand");
});

test("a recurring pattern shows its dates as evidence, and a referred group appears once", async () => {
  stubFetch({ [`GET /api/amaze/reports/${ID}`]: report() });
  renderWithTheme(<ReportsView devUser="dev-data-owner" roles={["data_owner"]} reportId={ID} />);
  const pattern = await screen.findByTestId("report-patterns");
  expect(pattern.textContent).toContain("best_sales_not_negative");
  expect(pattern.textContent).toContain("every Monday: 3 of 4 loads");
  expect(pattern.textContent).toContain("2026-10-12, 2026-10-19, 2026-10-26");
  expect(screen.getAllByTestId("report-referred")).toHaveLength(1);
});

test("a report says the defects raised, closed, open and overdue (7.25), and an old report without them says nothing", async () => {
  stubFetch({ [`GET /api/amaze/reports/${ID}`]: report({ numbers: numbers({ defects: { raised: 3, closed: 1, open_at_end: 2, overdue_at_end: 1,
    by_severity: { critical: 1, high: 1, medium: 0, low: 0 } } }) }) });
  renderWithTheme(<ReportsView devUser="dev-data-owner" roles={["data_owner"]} reportId={ID} />);
  const line = await screen.findByTestId("report-defects");
  expect(line.textContent).toContain("Defects: 3 raised and 1 closed in the period; at its end 2 open (1 overdue).");
  expect((line.querySelector("a") as HTMLAnchorElement).getAttribute("href")).toBe("#/defects");
  cleanup();
  stubFetch({ [`GET /api/amaze/reports/${ID}`]: report() });
  renderWithTheme(<ReportsView devUser="dev-data-owner" roles={["data_owner"]} reportId={ID} />);
  await screen.findByTestId("report-patterns");
  expect(screen.queryByTestId("report-defects")).toBeNull();
});

test("a report says how its products were used (7.27), and an old report without usage says nothing", async () => {
  stubFetch({ [`GET /api/amaze/reports/${ID}`]: report({ numbers: numbers({ usage: { queries: 4, downloads: 2, users: 3, rows_delivered: 158,
    by_product: [{ product_code: "syn_security_master", queries: 4, downloads: 2, users: 3, rows_delivered: 158 }] } }) }) });
  renderWithTheme(<ReportsView devUser="dev-data-owner" roles={["data_owner"]} reportId={ID} />);
  const line = await screen.findByTestId("report-usage");
  expect(line.textContent).toContain("Usage: 4 queries and 2 downloads by 3 people; 158 rows delivered.");
  expect(line.textContent).toContain("syn_security_master 4 queries, 2 downloads");
  cleanup();
  stubFetch({ [`GET /api/amaze/reports/${ID}`]: report() });
  renderWithTheme(<ReportsView devUser="dev-data-owner" roles={["data_owner"]} reportId={ID} />);
  await screen.findByTestId("report-patterns");
  expect(screen.queryByTestId("report-usage")).toBeNull();
});

const ALWAYS = [{ feed_id: "f1", feed_code: "syn_security_master", rule_key: "duplicate_key", failing_loads: 21,
  first_on: "2026-11-03", last_on: "2026-11-23" }];

test("a pattern, a rule that fails every load and a referred group each have a Raise defect button with their own source", async () => {
  const stub = stubFetch({ [`GET /api/amaze/reports/${ID}`]: report({ numbers: numbers({ always_failing: ALWAYS }) }),
    "POST /api/amaze/defects": { outcome: "source_not_found", reason: "Not now." } });
  renderWithTheme(<ReportsView devUser="dev-data-owner" roles={["data_owner"]} reportId={ID} />);
  await screen.findByTestId("report-patterns");
  const raised = async (name: string) => {
    fireEvent.click(screen.getByRole("button", { name }));
    fireEvent.click(screen.getByRole("button", { name: "Raise" }));
    await screen.findByText("Not now.");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    return JSON.parse(String(stub.mock.calls.filter(([u]) => String(u) === "/api/amaze/defects").at(-1)![1]!.body));
  };
  expect(await raised("Raise defect for the pattern")).toMatchObject({
    source_kind: "recurring_pattern", source_ref: "f1|best_sales_not_negative|weekday|Monday" });
  expect(await raised("Raise defect for the rule")).toMatchObject({ source_kind: "rule_failure", source_ref: "f1|duplicate_key" });
  expect(await raised("Raise defect for the referral")).toMatchObject({
    source_kind: "provider_referral", source_ref: "f1|best_sales_not_negative|-9.9", description: "Ask the provider." });
});

test("a rule that fails on every load has its own section, in a report and in a preview, and is no weekday pattern", async () => {
  stubFetch({ [LIST]: [], [`GET /api/amaze/reports/${ID}`]: report({ numbers: numbers({ patterns: [], always_failing: ALWAYS }) }),
    "GET /api/amaze/reports/preview?role=data_owner": numbers({ patterns: [], always_failing: ALWAYS }) });
  renderWithTheme(<ReportsView devUser="dev-data-owner" roles={["data_owner"]} reportId={ID} />);
  const section = await screen.findByTestId("report-always-failing");
  expect(section.textContent).toContain("duplicate_key");
  expect(section.textContent).toContain("fails on every load");
  expect(section.textContent).toContain("21 loads, 2026-11-03 to 2026-11-23");
  expect(screen.queryByTestId("report-patterns")).toBeNull();
  cleanup();
  renderWithTheme(<ReportsView devUser="dev-data-owner" roles={["data_owner"]} reportId={null} />);
  fireEvent.click(await screen.findByRole("button", { name: "Preview today so far (data owner)" }));
  expect((await screen.findByTestId("report-preview")).textContent).toContain("fails on every load");
});

test("a report made before the section existed shows none", async () => {
  stubFetch({ [`GET /api/amaze/reports/${ID}`]: report() }); // numbers() has no always_failing, as a stored 7.15 report
  renderWithTheme(<ReportsView devUser="dev-data-owner" roles={["data_owner"]} reportId={ID} />);
  expect((await screen.findByTestId("report-always-none")).textContent).toContain("None");
});

test("a refused narrative says why, and shows no text", async () => {
  stubFetch({ [`GET /api/amaze/reports/${ID}`]: report({ narrative: null, narrative_status: "refused",
    narrative_note: "The narrative stated 42, which is no number of this report; it was not kept." }) });
  renderWithTheme(<ReportsView devUser="dev-data-owner" roles={["data_owner"]} reportId={ID} />);
  expect((await screen.findByTestId("report-narrative")).textContent).toContain("which is no number of this report");
  expect(screen.getByTestId("report-totals").textContent).toContain("Loads2"); // the numbers stand
});

test("New version asks the API for the same report again and shows its version", async () => {
  const fetchStub = stubFetch({ [`GET /api/amaze/reports/${ID}`]: report(),
    "POST /api/amaze/reports": { result: { outcome: "report_written", report_id: "r9", version: 2 } } });
  renderWithTheme(<ReportsView devUser="dev-data-owner" roles={["data_owner"]} reportId={ID} />);
  fireEvent.click(await screen.findByRole("button", { name: "New version" }));
  await waitFor(() => expect(fetchStub.mock.calls.some(([u, i]) => String(u).endsWith("/api/amaze/reports") && i?.method === "POST"
    && String(i?.body).includes('"period_start":"2026-11-02"') && String(i?.body).includes('"role":"data_owner"'))).toBe(true));
  expect((await screen.findByTestId("report-made")).textContent).toContain("version 2");
});

test("an exception manager makes and previews a report of their own, in the role they decide as (7.26)", async () => {
  const fetchStub = stubFetch({ [LIST]: [], "GET /api/amaze/reports/preview?role=exception_manager": numbers({ subject_role: "exception_manager" }),
    "POST /api/amaze/reports": { result: { outcome: "report_written", report_id: "r9", version: 1 } } });
  renderWithTheme(<ReportsView devUser="dev-exceptions" roles={["exception_manager", "operations"]} reportId={null} />);
  expect(screen.queryByRole("button", { name: /\(data owner\)/ })).toBeNull();
  fireEvent.click(await screen.findByRole("button", { name: "Preview today so far (exception manager)" }));
  expect((await screen.findByTestId("report-preview")).textContent).toContain("Preview: not stored");
  fireEvent.click(screen.getByRole("button", { name: "Make yesterday's report (exception manager)" }));
  await waitFor(() => expect(fetchStub.mock.calls.some(([u, i]) => String(u).endsWith("/api/amaze/reports") && i?.method === "POST"
    && String(i?.body).includes('"role":"exception_manager"'))).toBe(true));
});

test("Preview today so far shows the numbers marked as not stored and writes no report", async () => {
  const fetchStub = stubFetch({ [LIST]: [], "GET /api/amaze/reports/preview?role=data_owner": numbers() });
  renderWithTheme(<ReportsView devUser="dev-data-owner" roles={["data_owner"]} reportId={null} />);
  fireEvent.click(await screen.findByRole("button", { name: "Preview today so far (data owner)" }));
  const preview = await screen.findByTestId("report-preview");
  expect(preview.textContent).toContain("Preview: not stored");
  expect(preview.textContent).toContain("Loads2");
  expect(preview.textContent).toContain("every Monday: 3 of 4 loads");
  expect(fetchStub.mock.calls.some(([, i]) => i?.method === "POST")).toBe(false);
});
