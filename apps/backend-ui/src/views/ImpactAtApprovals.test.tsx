import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { FeedScheduleT, ImpactResult } from "../api";
import { FEED_ID, PEOPLE, feedPage, feedRoutes, renderWithTheme, stubFetch, USERS } from "../test/fixtures";
import DriftSection from "./DriftSection";
import FeedLifecycle from "./FeedLifecycle";
import FeedView from "./FeedView";
import GlossaryUploads from "./GlossaryUploads";
import ScheduleSection from "./ScheduleSection";

// Phase 7.23, T3: at every approval that touches a live feed the Impact panel is above the approve button, and a breaking
// impact needs the tick "I have seen the impact" before the button works. The tick is the browser's; the API is unchanged.

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const IMPACT = "POST /api/amaze/impact";
const NAMES = Object.fromEntries(PEOPLE.map((p) => [p.id, p.display_name]));
const item = (severity: "breaking" | "changed" | "informational") => ({
  change_kind: "x", summary: "A change touches this product.", feed_code: "syn_test_feed", product_code: "syn_test_feed",
  product_name: "Test product", severity,
  columns: [{ element_key: "volume", name: "Volume", source_column: "qty", severity, effect: "its type changes" }],
  consumers: { count: 1, user_ids: ["dev-requester"], names: ["Riley Requester"] } });
const found = (severity: "breaking" | "changed" | "informational"): ImpactResult => ({ outcome: "impact_found", severity, items: [item(severity)] });
const none: ImpactResult = { outcome: "no_impact", reason: "Nothing a consumer has is touched." };

const sentImpact = (fetchStub: ReturnType<typeof stubFetch>) =>
  fetchStub.mock.calls.filter(([u, i]) => String(u) === "/api/amaze/impact" && i?.method === "POST")
    .map(([, i]) => JSON.parse(String(i?.body)) as { feed_id: string | null; changes: Record<string, unknown>[] });
const disabled = (el: HTMLElement) => (el as HTMLButtonElement).disabled;
const tick = async () => fireEvent.click(await screen.findByTestId("impact-seen"));

// ---------------------------------------------------------------- drift actions

const DRIFT = `GET /api/amaze/feeds/${FEED_ID}/drift`;
const action = (over = {}) => ({ proposal_id: "p1", action: "accept_type_change", columns: ["BEST_DPS"], params: { from: "DOUBLE", to: "VARCHAR" },
  applied_by: "manual", reason: "BEST_DPS was DOUBLE and is VARCHAR.", origin: "rule", status: "pending", ...over });
const drift = (actions = [action()]) => ({ load_id: "l1", actions, report: { new_columns: [], missing_columns: [], order_changed: false,
  order_before: [], order_after: [], type_changes: [{ column: "BEST_DPS", was: "DOUBLE", now: "VARCHAR" }], rule_rises: [] } });

test("a drift action shows its impact above Select; a breaking one needs the tick", async () => {
  const fetchStub = stubFetch({ [DRIFT]: drift(), [IMPACT]: found("breaking"), "POST /api/amaze/proposals/p1/decision": { proposal: {} } });
  renderWithTheme(<DriftSection feedId={FEED_ID} devUser="dev-operator" canAct />);
  const card = await screen.findByTestId("drift-action-p1");
  expect(await within(card).findByTestId("impact-panel")).toBeTruthy();
  expect(sentImpact(fetchStub)[0]).toEqual({ feed_id: FEED_ID, changes: [{ kind: "column_type_changed", column: "BEST_DPS", was: "DOUBLE", now: "VARCHAR" }] });
  const select = within(card).getByRole("button", { name: "Select" });
  expect(disabled(select)).toBe(true);
  await tick();
  expect(disabled(select)).toBe(false);
  fireEvent.click(select);
  await waitFor(() => expect(fetchStub.mock.calls.some(([u]) => String(u).endsWith("/p1/decision"))).toBe(true));
});

test("a drift action whose impact is not breaking can be selected at once", async () => {
  stubFetch({ [DRIFT]: drift([action({ action: "map_new_column", columns: ["BEST_FCF"], params: {} })]), [IMPACT]: found("informational") });
  renderWithTheme(<DriftSection feedId={FEED_ID} devUser="dev-operator" canAct />);
  const card = await screen.findByTestId("drift-action-p1");
  await within(card).findByTestId("impact-panel");
  expect(screen.queryByTestId("impact-seen")).toBeNull();
  await waitFor(() => expect(disabled(within(card).getByRole("button", { name: "Select" }))).toBe(false));
});

test("each kind of drift action asks for the matching change; an action that touches no column asks for none", async () => {
  const fetchStub = stubFetch({ [DRIFT]: drift([
    action({ proposal_id: "a", action: "map_new_column", columns: ["BEST_FCF"], params: {} }),
    action({ proposal_id: "b", action: "review_missing_column", columns: ["BEST_BPS"], params: {} }),
    action({ proposal_id: "c", action: "exclude_column", columns: ["BEST_CAPEX"], params: {} }),
    action({ proposal_id: "d", action: "review_rule", columns: [], params: { rule_key: "r" } })]), [IMPACT]: none });
  renderWithTheme(<DriftSection feedId={FEED_ID} devUser="dev-operator" canAct />);
  await screen.findByTestId("drift-action-d");
  await waitFor(() => expect(sentImpact(fetchStub)).toHaveLength(3));
  expect(sentImpact(fetchStub).map((b) => b.changes[0].kind).sort()).toEqual(["column_added", "column_ignored", "column_removed"]);
  expect(within(screen.getByTestId("drift-action-d")).queryByTestId("impact-none")).toBeNull();
});

// ---------------------------------------------------------------- a mapping approval on the feed page

test("a pending mapping on a live feed shows its impact; a breaking one needs the tick", async () => {
  const user = USERS[1];
  const fetchStub = stubFetch({ ...feedRoutes(feedPage(), user), [IMPACT]: found("breaking") });
  renderWithTheme(<FeedView feedId={FEED_ID} devUser={user.id} me={user} people={NAMES} canAct={false} canRun={false} canMap
                            changed={0} onChange={() => undefined} />);
  const row = await screen.findByTestId("pending-mapping");
  await within(row.closest("tr") as HTMLElement).findByTestId("impact-panel");
  expect(sentImpact(fetchStub).some((b) => b.changes[0].kind === "mapping_changed" && b.changes[0].column === "qty"
                                         && b.changes[0].element_key === "volume")).toBe(true);
  const approve = screen.getByTestId("approve-mapping");
  expect(disabled(approve)).toBe(true);
  await tick();
  expect(disabled(approve)).toBe(false);
});

// ---------------------------------------------------------------- a glossary file's update rows

const AT = "2026-11-25T09:00:00Z";
const grow = (over: Record<string, unknown>) => ({ row: 1, key: "best_fcf", label: "new", detail: null, changes: [], used_by_mappings: null,
  element: {}, proposal_id: "p1", status: "pending", decided_by: null, note: null, ...over });
const UPLOAD = { id: "u1", created_at: AT, uploaded_by: "dev-glossary-owner", file_name: "g.csv", counts: { new: 1, update: 1 },
  rows: [grow({}), grow({ row: 2, key: "close_price", label: "update", changes: ["data_type"], used_by_mappings: 2, proposal_id: "p2" })] };

function showUploads(impact: ImpactResult) {
  const fetchStub = stubFetch({
    "GET /api/amaze/glossary/uploads": [{ id: "u1", created_at: AT, uploaded_by: "dev-glossary-owner", file_name: "g.csv", counts: UPLOAD.counts }],
    "GET /api/amaze/glossary/uploads/u1": UPLOAD, [IMPACT]: impact });
  renderWithTheme(<GlossaryUploads devUser="dev-glossary-owner" canDecide people={NAMES} changed={0} domains={[]} onChange={() => undefined} />);
  return fetchStub;
}

test("ticking an update row shows the impact of the glossary change; a breaking one needs the tick before Approve selected", async () => {
  const fetchStub = showUploads(found("breaking"));
  fireEvent.click(await screen.findByLabelText("Select row 2"));
  expect(await screen.findByTestId("impact-panel")).toBeTruthy();
  expect(sentImpact(fetchStub)[0]).toEqual({ feed_id: null, changes: [{ kind: "glossary_import", proposal_id: "p2" }] });
  expect(disabled(screen.getByTestId("approve-selected"))).toBe(true);
  await tick();
  expect(disabled(screen.getByTestId("approve-selected"))).toBe(false);
});

test("a new row alone has no impact to show and Approve selected works", async () => {
  const fetchStub = showUploads(found("breaking"));
  fireEvent.click(await screen.findByLabelText("Select row 1"));
  expect(disabled(screen.getByTestId("approve-selected"))).toBe(false);
  expect(screen.queryByTestId("impact-panel")).toBeNull();
  expect(sentImpact(fetchStub)).toHaveLength(0);
});

// ---------------------------------------------------------------- Change schedule

const version = (): FeedScheduleT => ({ id: "s1", feed_id: FEED_ID, version: 1, kind: "recurring", frequency: "business_days", weekday: null,
  day_of_month: null, expected_time: "07:00:00", grace_minutes: 60, timezone: "UTC", notify_owner: true, decided_by: "dev-backend-team",
  created_at: "2026-11-02T08:00:00Z" });

test("Change schedule shows the impact of the new schedule; a breaking one needs the tick before Save", async () => {
  const fetchStub = stubFetch({ [IMPACT]: found("breaking") });
  renderWithTheme(<ScheduleSection feedId={FEED_ID} schedule={version()} schedules={[version()]} me={USERS[0]} devUser={USERS[0].id}
                                   onChanged={() => undefined} />);
  fireEvent.click(screen.getByTestId("schedule-change"));
  fireEvent.click(screen.getByTestId("feed-schedule-kind-one_time"));
  expect(await screen.findByTestId("impact-panel")).toBeTruthy();
  expect(sentImpact(fetchStub).at(-1)).toEqual({ feed_id: FEED_ID, changes: [{ kind: "schedule_changed", schedule: { kind: "one_time" } }] });
  expect(disabled(screen.getByTestId("schedule-save"))).toBe(true);
  await tick();
  expect(disabled(screen.getByTestId("schedule-save"))).toBe(false);
});

// ---------------------------------------------------------------- Pause and Delete

const FEED = { id: FEED_ID, code: "syn_test_feed", stage: "registered" as const, owner_id: "dev-data-owner" };
const OWNER = { id: "dev-data-owner", display_name: "Devon Owner", email: "d@example.test", roles: ["data_owner"], app: "backend" as const };

test.each([["Pause", "feed_paused", "Why it is paused", "Pause feed"], ["Delete", "feed_deleted", "Why it is deleted", "Delete feed"]])(
  "%s shows its impact in the dialog; a breaking one needs the tick", async (open, kind, label, go) => {
    const fetchStub = stubFetch({ [IMPACT]: found("breaking") });
    renderWithTheme(<FeedLifecycle feed={FEED} me={OWNER} devUser={OWNER.id} onChanged={vi.fn()} onDeleted={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: open }));
    fireEvent.change(screen.getByLabelText(label), { target: { value: "A reason" } });
    if (open === "Delete") fireEvent.change(screen.getByLabelText("Type syn_test_feed to confirm"), { target: { value: "syn_test_feed" } });
    expect(await screen.findByTestId("impact-panel")).toBeTruthy();
    expect(sentImpact(fetchStub)[0]).toEqual({ feed_id: FEED_ID, changes: [{ kind }] });
    expect(disabled(screen.getByRole("button", { name: go }))).toBe(true);
    await tick();
    expect(disabled(screen.getByRole("button", { name: go }))).toBe(false);
  });

test("Resume asks for no impact", async () => {
  const fetchStub = stubFetch({ [IMPACT]: found("breaking") });
  renderWithTheme(<FeedLifecycle feed={{ ...FEED, stage: "paused" }} me={OWNER} devUser={OWNER.id} onChanged={vi.fn()} onDeleted={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Resume" }));
  fireEvent.change(screen.getByLabelText("Why it is resumed"), { target: { value: "Back" } });
  expect(disabled(screen.getByRole("button", { name: "Resume feed" }))).toBe(false);
  expect(sentImpact(fetchStub)).toHaveLength(0);
});

// ---------------------------------------------------------------- Approve go-live (version 2 and later)

const LATEST = { id: "g", created_at: AT, feed_id: FEED_ID, version: 1, proposal_id: "p", approved_by: "dev-data-owner", mapping_ids: [],
  rule_ids: [], test_load_id: "l", hypercare_until: "2026-11-28" };
const SUMMARY = { id: "sum-1", payload: { summary: "Ready.", highlights: [], risks: [], unmapped_columns: [], rejected_glossary: [] } };

function showGoLive(latest: typeof LATEST | null, impact: ImpactResult) {
  const user = { ...USERS[0], id: "dev-data-owner", roles: ["data_owner", "backend_team"] };
  const page = feedPage({ go_live: { latest, hypercare_active: true, pending_summary: SUMMARY as never } });
  const fetchStub = stubFetch({ ...feedRoutes(page, user), [IMPACT]: impact,
    [`GET /api/amaze/feeds/${FEED_ID}/pipeline-runs`]: [] });
  renderWithTheme(<FeedView feedId={FEED_ID} devUser={user.id} me={user} people={NAMES} canAct canRun canMap={false}
                            changed={0} onChange={() => undefined} />);
  return fetchStub;
}

test("the second go-live shows what the new code version touches; a breaking one needs the tick", async () => {
  const fetchStub = showGoLive(LATEST, found("breaking"));
  const summary = await screen.findByTestId("go-live-summary");
  await within(summary).findByTestId("impact-panel");
  expect(sentImpact(fetchStub).some((b) => b.changes[0].kind === "new_code_version" && b.feed_id === FEED_ID)).toBe(true);
  expect(disabled(screen.getByTestId("approve-go-live"))).toBe(true);
  await tick();
  expect(disabled(screen.getByTestId("approve-go-live"))).toBe(false);
});

test("the first go-live asks for no impact: nothing consumes the feed yet", async () => {
  const fetchStub = showGoLive(null, found("breaking"));
  await screen.findByTestId("go-live-summary");
  expect(screen.queryByTestId("impact-panel")).toBeNull();
  expect(sentImpact(fetchStub).some((b) => b.changes[0].kind === "new_code_version")).toBe(false);
  await waitFor(() => expect(disabled(screen.getByTestId("approve-go-live"))).toBe(false));
});
