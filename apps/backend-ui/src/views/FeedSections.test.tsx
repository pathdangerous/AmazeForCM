import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { DeliveriesShown, DeliveryRowT, FeedScheduleT, PendingRule, User } from "../api";
import { FEED_ID, feedPage, feedRoutes, PEOPLE, renderWithTheme, stubFetch } from "../test/fixtures";
import FeedView from "./FeedView";

// Phase 7.28: the feed page's index, collapsible sections, "Back to index" and the "!" for a decision waiting on the
// current user. Synthetic answers for a stubbed fetch (src/test/fixtures.ts).

const NAMES = Object.fromEntries(PEOPLE.map((p) => [p.id, p.display_name]));
const OLIVE: User = { id: "dev-operator", display_name: "Olive Operator", email: "olive@example.test", app: "backend",
                      roles: ["backend_team", "data_owner", "data_steward", "checker", "glossary_owner"] };
const EDEN: User = { id: "dev-exceptions", display_name: "Eden Exceptions", email: "eden@example.test", app: "backend",
                     roles: ["exception_manager", "operations"] };
const AT = "2026-11-18T09:00:00Z";
const SCHEDULE: FeedScheduleT = {
  id: "s1", feed_id: FEED_ID, version: 1, kind: "recurring", frequency: "business_days", weekday: null, day_of_month: null,
  expected_time: "07:00:00", grace_minutes: 60, timezone: "UTC", notify_owner: true, decided_by: "dev-backend-team",
  created_at: "2026-11-01T08:00:00Z",
};
const KEY = `amaze.feed.${FEED_ID}.collapsed`;
const scrollIntoView = vi.fn();

beforeEach(() => {
  scrollIntoView.mockReset();
  Element.prototype.scrollIntoView = scrollIntoView;
  localStorage.clear();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  localStorage.clear();
});

type Props = Partial<Parameters<typeof FeedView>[0]>;
function props(user: User, over: Props = {}): Parameters<typeof FeedView>[0] {
  return {
    feedId: FEED_ID, devUser: user.id, me: user, people: NAMES, canAct: user.roles.includes("backend_team"),
    canRun: false, canMap: user.roles.includes("data_steward"), changed: 0, onChange: () => undefined, fourEyes: true, ...over };
}
function show(page = feedPage({ schedule: SCHEDULE }), user: User = OLIVE, over: Props = {}, extra: Record<string, unknown> = {}) {
  stubFetch({ ...feedRoutes(page, user), ...extra });
  return renderWithTheme(<FeedView {...props(user, over)} />);
}

const candidate = (over: Partial<ReturnType<typeof feedPage>> = {}) => feedPage({
  schedule: SCHEDULE, feed: { ...feedPage().feed, stage: "candidate" }, registration: null, signoffs: [], summary: null,
  summary_status: null, next_action: "summarise", columns: [], ...over });

const twoCandidates = () => feedPage({
  schedule: SCHEDULE,
  columns: feedPage().columns.map((c) => c.name === "qty"
    ? { ...c, pending: { proposal_id: "proposal-2", candidates: ["volume", "quantity"], recommended: "volume", reason: "Same name." } } : c) });

const indexNames = () => within(screen.getByTestId("feed-index")).queryAllByTestId(/^index-/).map((e) => e.getAttribute("data-testid")!.slice(6));
const detailsOf = (name: string) => screen.getByTestId(`section-${name}`).querySelector("details") as HTMLDetailsElement;
const summaryOf = (name: string) => detailsOf(name).querySelector("summary") as HTMLElement;
const headingOf = (name: string) => screen.getByTestId(`section-${name}`).querySelector("h3") as HTMLElement;

function rule(over: Partial<PendingRule> = {}): PendingRule {
  return {
    id: "rule-1", status: "pending", created_at: AT,
    payload: { rule_key: "qty_positive", sql: "select _row from curated", description: "Quantity is positive",
               element_keys: ["volume"], template: null,
               backtest: { status: "ran", total_rows: 10, flagged_rows: 1, share: 0.1, deliveries: [] } },
    required_approver_roles: ["data_steward", "checker"], decisions: [], ...over };
}
const decision = (by: string, role: string) => ({ id: "d1", created_at: AT, step: 1, role, decided_by: by, decision: "approved" as const, note: null });

// ---- a. the index

test("a: the index lists only the sections rendered now, in page order, with each section's own title", async () => {
  show(feedPage({ schedule: SCHEDULE }));
  await screen.findByTestId("feed-index");
  expect(indexNames()).toEqual(["source", "schedule", "requirements", "file", "profile", "summary", "registration",
    "glossary-builder", "mapping", "rules", "go-live", "code", "loads", "history"]);
  expect(screen.getByTestId("index-mapping").textContent).toContain("Mapping");
  expect(screen.getByTestId("index-profile").textContent).toContain("Profile 1");
  // page order is the order of the sections in the document
  const inPage = [...document.querySelectorAll('[data-testid^="section-"]')].map((e) => e.getAttribute("data-testid")!.slice(8));
  expect(indexNames()).toEqual(inPage);
});

test("a: a candidate feed has no Mapping section and no Mapping link", async () => {
  show(candidate());
  await screen.findByTestId("feed-index");
  expect(screen.queryByTestId("section-mapping")).toBeNull();
  expect(screen.queryByTestId("index-mapping")).toBeNull();
  expect(indexNames()).toContain("source");
});

// ---- b. a link opens a collapsed section, scrolls to it and focuses its heading

test("b: an index link opens a collapsed section, scrolls it into view and focuses its heading", async () => {
  show();
  await screen.findByTestId("feed-index");
  fireEvent.click(screen.getByRole("button", { name: "Collapse all" }));
  expect(detailsOf("mapping").open).toBe(false);
  scrollIntoView.mockClear();
  fireEvent.click(screen.getByTestId("index-mapping"));
  expect(detailsOf("mapping").open).toBe(true);
  expect(scrollIntoView).toHaveBeenCalled();
  expect(document.activeElement).toBe(headingOf("mapping"));
  expect(detailsOf("rules").open).toBe(false); // the other sections stay as they were
});

// ---- c. collapsing keeps what is inside

test("c: collapsing Mapping with a half-made choice, then expanding it, keeps the choice and the note", async () => {
  show(twoCandidates());
  await screen.findByTestId("section-mapping");
  const volume = () => screen.getByRole("radio", { name: /volume/ }) as HTMLInputElement;
  const quantity = () => screen.getByRole("radio", { name: /quantity/ }) as HTMLInputElement;
  fireEvent.click(quantity());
  fireEvent.change(screen.getByLabelText("Note for qty"), { target: { value: "half way" } });
  expect(quantity().checked).toBe(true);
  fireEvent.click(summaryOf("mapping")); // collapse
  expect(detailsOf("mapping").open).toBe(false);
  expect(screen.getByTestId("section-mapping").querySelector('[data-testid="mapping-table"]')).not.toBeNull(); // still mounted
  fireEvent.click(summaryOf("mapping")); // expand
  expect(detailsOf("mapping").open).toBe(true);
  expect(quantity().checked).toBe(true);
  expect(volume().checked).toBe(false);
  expect((screen.getByLabelText("Note for qty") as HTMLInputElement).value).toBe("half way");
});

// ---- d. collapse all, expand all, and what is remembered

test("d: Collapse all and Expand all", async () => {
  show();
  await screen.findByTestId("feed-index");
  const all = () => [...document.querySelectorAll('[data-testid^="section-"] > details')] as HTMLDetailsElement[];
  expect(all().length).toBeGreaterThan(5);
  expect(all().every((d) => d.open)).toBe(true); // sections start open
  fireEvent.click(screen.getByRole("button", { name: "Collapse all" }));
  expect(all().every((d) => !d.open)).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Expand all" }));
  expect(all().every((d) => d.open)).toBe(true);
});

test("d: the state is restored for the same feed after a remount, and not for another feed", async () => {
  const first = show();
  await screen.findByTestId("feed-index");
  fireEvent.click(summaryOf("rules"));
  expect(JSON.parse(localStorage.getItem(KEY) ?? "{}")).toMatchObject({ rules: true });
  first.unmount();

  show();
  await screen.findByTestId("feed-index");
  expect(detailsOf("rules").open).toBe(false);
  expect(detailsOf("mapping").open).toBe(true);
  cleanup();

  const OTHER = "00000000-0000-4000-8000-0000000000f2";
  const other = feedPage({ schedule: SCHEDULE, feed: { ...feedPage().feed, id: OTHER } });
  stubFetch(feedRoutes(other, OLIVE));
  renderWithTheme(<FeedView {...props(OLIVE, { feedId: OTHER })} />);
  await screen.findByTestId("feed-index");
  expect(detailsOf("rules").open).toBe(true);
});

test("d: when localStorage throws, everything starts open and nothing crashes", async () => {
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
  show();
  await screen.findByTestId("feed-index");
  expect(detailsOf("rules").open).toBe(true);
  fireEvent.click(summaryOf("rules"));
  expect(detailsOf("rules").open).toBe(false); // it still works for this visit
  fireEvent.click(screen.getByRole("button", { name: "Expand all" }));
  expect(detailsOf("rules").open).toBe(true);
});

// ---- e. back to index

test("e: Back to index is hidden at the top, shown after scrolling past the index, and returns focus to the index", async () => {
  show();
  const index = await screen.findByTestId("feed-index");
  expect(screen.queryByTestId("back-to-index")).toBeNull();
  const rect = (bottom: number) => ({ top: bottom - 40, bottom, left: 0, right: 100, width: 100, height: 40, x: 0, y: bottom - 40,
                                      toJSON: () => ({}) }) as DOMRect;
  const spy = vi.spyOn(index, "getBoundingClientRect").mockReturnValue(rect(-50));
  fireEvent.scroll(window);
  const button = await screen.findByTestId("back-to-index");
  expect(button.textContent).toContain("Back to index");
  scrollIntoView.mockClear();
  fireEvent.click(button);
  expect(scrollIntoView).toHaveBeenCalled();
  expect(document.activeElement).toBe(screen.getByTestId(`index-${indexNames()[0]}`));
  spy.mockReturnValue(rect(80)); // back at the top: the index is on screen again
  fireEvent.scroll(window);
  await waitFor(() => expect(screen.queryByTestId("back-to-index")).toBeNull());
});

// ---- f, g, h. the "!"

test("f: Olive with a pending mapping sees the ! on the index link and on the summary, also while collapsed; Eden does not", async () => {
  show(feedPage({ schedule: SCHEDULE }), OLIVE);
  expect(await screen.findByTestId("attention-mapping")).toBeTruthy();
  expect(screen.getByTestId("attention-mapping").getAttribute("aria-label")).toBe("Action needed");
  expect(within(summaryOf("mapping")).getByTestId("summary-attention-mapping")).toBeTruthy();
  fireEvent.click(summaryOf("mapping"));
  expect(detailsOf("mapping").open).toBe(false);
  expect(within(summaryOf("mapping")).getByTestId("summary-attention-mapping")).toBeTruthy();
  expect(screen.getByTestId("tab-attention-overview")).toBeTruthy();
  cleanup();

  show(feedPage({ schedule: SCHEDULE }), EDEN);
  await screen.findByTestId("feed-index");
  expect(screen.queryByTestId("attention-mapping")).toBeNull();
  expect(screen.queryByTestId("summary-attention-mapping")).toBeNull();
  expect(screen.queryByTestId("tab-attention-overview")).toBeNull();
});

test("g: with four-eyes on, Olive sees no ! for a rule she decided the first step of herself; with it off she does", async () => {
  const mine = rule({ decisions: [decision(OLIVE.id, "data_steward")] });
  const withRule = (r: PendingRule) => feedPage({ schedule: SCHEDULE, rules: { current: [], pending: [r], rejected_keys: [] },
    columns: feedPage().columns.map((c) => ({ ...c, pending: null, mapped_to: c.mapped_to ?? "volume" })) });
  show(withRule(mine), OLIVE, { fourEyes: true });
  await screen.findByTestId("section-rules");
  expect(screen.queryByTestId("attention-rules")).toBeNull();
  cleanup();

  show(withRule(mine), OLIVE, { fourEyes: false }); // one person may decide both steps
  expect(await screen.findByTestId("attention-rules")).toBeTruthy();
  cleanup();

  show(withRule(rule()), OLIVE, { fourEyes: true }); // nobody has decided yet: the steward's step is Olive's
  expect(await screen.findByTestId("attention-rules")).toBeTruthy();
  cleanup();

  show(withRule(rule()), EDEN, { fourEyes: true }); // Eden holds neither role
  await screen.findByTestId("section-rules");
  expect(screen.queryByTestId("attention-rules")).toBeNull();
});

test("h: after approving the pending mapping, its ! and the Overview tab's ! disappear", async () => {
  let page = feedPage({ schedule: SCHEDULE });
  const mapped = feedPage({ schedule: SCHEDULE,
    columns: feedPage().columns.map((c) => c.name === "qty" ? { ...c, mapped_to: "volume", mapped_version: 1, pending: null } : c) });
  const routes = feedRoutes(page, OLIVE);
  Object.defineProperty(routes, `GET /api/amaze/feeds/${FEED_ID}`, { get: () => page, enumerable: true });
  routes["POST /api/amaze/proposals/proposal-2/decision"] = { proposal: { id: "proposal-2", status: "approved" } };
  stubFetch(routes);
  function Harness() {
    const [changed, setChanged] = useState(0);
    return <FeedView {...props(OLIVE, { changed, onChange: () => setChanged((c) => c + 1) })} />;
  }
  renderWithTheme(<Harness />);
  expect(await screen.findByTestId("attention-mapping")).toBeTruthy();
  expect(screen.getByTestId("tab-attention-overview")).toBeTruthy();
  page = mapped;
  await waitFor(() => expect((screen.getByTestId("approve-mapping") as HTMLButtonElement).disabled).toBe(false)); // its impact is read
  fireEvent.click(screen.getByTestId("approve-mapping"));
  await waitFor(() => expect(screen.queryByTestId("attention-mapping")).toBeNull());
  expect(screen.queryByTestId("summary-attention-mapping")).toBeNull();
  expect(screen.queryByTestId("tab-attention-overview")).toBeNull();
});

// ---- i. the sections that never raise a "!"

test("i: Source, Requirements, Latest file, Profile, Summary, Registration, Generated code and History never show a !, nor do tools", async () => {
  // Olive holds every role; the page has a pending mapping, a pending rule and a pending summary for her, and tool buttons
  const page = feedPage({
    schedule: SCHEDULE, rules: { current: [], pending: [rule()], rejected_keys: [] },
    columns: feedPage().columns.map((c) => ({ ...c, mapped_to: c.mapped_to ?? "volume", pending: null })), // Propose again shows
  });
  show(page, OLIVE);
  await screen.findByTestId("index-history");
  expect(screen.getAllByTestId("propose-again").length).toBeGreaterThan(0);
  for (const name of ["source", "requirements", "file", "profile", "summary", "registration", "code", "history"]) {
    expect(screen.queryByTestId(`attention-${name}`), name).toBeNull();
    expect(screen.queryByTestId(`summary-attention-${name}`), name).toBeNull();
  }
  expect(screen.getByTestId("attention-rules")).toBeTruthy(); // the pending rule is Olive's
});

test("i: Loads raises no ! while the page does not say that a stored file waits (7.28b tests the case where it does)", async () => {
  show(feedPage({ schedule: SCHEDULE, go_live: { latest: { id: "g", created_at: AT, feed_id: FEED_ID, version: 1, proposal_id: "p",
    approved_by: "dev-data-owner", mapping_ids: [], rule_ids: [], test_load_id: "t", hypercare_until: AT }, hypercare_active: true,
    pending_summary: null } }), { ...EDEN, roles: ["operations"] });
  await screen.findByTestId("index-loads");
  expect(screen.getByTestId("load-now")).toBeTruthy(); // Load now is there, and still no !
  expect(screen.queryByTestId("attention-loads")).toBeNull();
});

test("the schedule is a ! for someone who may give it when the feed has none, and not when it has one", async () => {
  show(feedPage(), OLIVE); // no schedule
  expect(await screen.findByTestId("attention-schedule")).toBeTruthy();
  cleanup();
  show(feedPage({ schedule: SCHEDULE }), OLIVE);
  await screen.findByTestId("index-schedule");
  expect(screen.queryByTestId("attention-schedule")).toBeNull();
  cleanup();
  show(feedPage(), EDEN); // Eden may not set it
  await screen.findByTestId("index-schedule");
  expect(screen.queryByTestId("attention-schedule")).toBeNull();
});

test("a go-live waiting for the owner is a ! for the named owner only", async () => {
  const summary = { id: "gl-1", status: "pending" as const, created_at: AT,
    payload: { summary: "Ready.", highlights: [], risks: [], unmapped_columns: [], rejected_glossary: [] },
    required_approver_roles: ["data_owner"], decisions: [] };
  const page = feedPage({ schedule: SCHEDULE, feed: { ...feedPage().feed, owner_id: OLIVE.id },
    registration: { ...feedPage().registration!, owner_id: OLIVE.id },
    go_live: { latest: null, hypercare_active: false, pending_summary: summary } });
  show(page, OLIVE);
  expect(await screen.findByTestId("attention-go-live")).toBeTruthy();
  cleanup();
  show(page, { ...OLIVE, id: "dev-someone", roles: ["data_owner"] }); // holds the role, is not the named owner
  await screen.findByTestId("index-go-live");
  expect(screen.queryByTestId("attention-go-live")).toBeNull();
});

test("a sign-off waiting for someone who may do it is a ! on its section", async () => {
  show(candidate({ next_action: "sign_off", summary: feedPage().summary }), OLIVE);
  expect(await screen.findByTestId("attention-signoff")).toBeTruthy();
  cleanup();
  show(candidate({ next_action: "sign_off", summary: feedPage().summary }), EDEN, { canAct: false });
  await screen.findByTestId("index-source");
  expect(screen.queryByTestId("section-signoff")).toBeNull();
  expect(screen.queryByTestId("attention-signoff")).toBeNull();
});

test("a drift action waiting for the steward is a ! on the Drift section, none for someone who cannot choose", async () => {
  const drift = { load_id: "load-1", report: { new_columns: ["coupon"], missing_columns: [], type_changes: [], order_changed: false, rule_rises: [] },
    actions: [{ proposal_id: "drift-1", action: "map_new_column", columns: ["coupon"], params: {}, applied_by: "agent", origin: "agent",
                reason: "A new column.", status: "pending" }] };
  const url = `GET /api/amaze/feeds/${FEED_ID}/drift`;
  show(feedPage({ schedule: SCHEDULE }), OLIVE, {}, { [url]: drift });
  expect(await screen.findByTestId("attention-drift")).toBeTruthy();
  cleanup();
  show(feedPage({ schedule: SCHEDULE }), EDEN, {}, { [url]: drift });
  await screen.findByTestId("index-drift");
  expect(screen.queryByTestId("attention-drift")).toBeNull();
});

test("an exception group waiting for the exception manager is a ! on Exceptions, for the manager only", async () => {
  const counts = [{ load_id: "load-1", received_at: AT, status: "held", purpose: "scheduled", rows: 10, flagged_rows: 2, exceptions: 2 }];
  const exceptions = { load_id: "load-1", feed_id: FEED_ID, status: "held", can_fix: true, rows: 10, flagged_rows: 2, exceptions: 2,
    total_groups: 1, limit: 50, offset: 0,
    groups: [{ group_key: "g1", rule_key: "qty_positive", description: null, elements: ["volume"], pattern: "9", exceptions: 2,
               samples: [], state: "open", fix: null }] };
  const extra = { [`GET /api/amaze/feeds/${FEED_ID}/exceptions`]: counts, "GET /api/amaze/loads/load-1/exceptions?offset=0": exceptions };
  const waits = [{ role: "exception_manager", person: null, decided_by: [], groups: 1 }]; // 7.28b: the page says what waits
  show(feedPage({ schedule: SCHEDULE, exception_waits: waits }), EDEN, {}, extra);
  expect(await screen.findByTestId("attention-exceptions")).toBeTruthy();
  cleanup();
  show(feedPage({ schedule: SCHEDULE, exception_waits: waits }), { ...OLIVE, roles: ["backend_team"] }, {}, extra);
  await screen.findByTestId("index-exceptions");
  expect(screen.queryByTestId("attention-exceptions")).toBeNull();
});

test("the Defects tab shows no ! when the page says no open defect of this feed is assigned to the user", async () => {
  show(feedPage({ schedule: SCHEDULE }), OLIVE);
  await screen.findByTestId("feed-index");
  expect(screen.getByTestId("feed-tab-defects").querySelector('[aria-label="Action needed"]')).toBeNull();
});

// ---- j. the Deliveries tab, and the tabs that stay as they were

const DAILY = (day: number, over: Partial<DeliveryRowT> = {}): DeliveryRowT => {
  const dd = String(day).padStart(2, "0");
  return { due_at: `2026-11-${dd}T07:00:00Z`, schedule_version: 1, grace_minutes: 60, status: "on_time", timing: "on_time", result: "released",
           load_id: `l${day}`, received_at: `2026-11-${dd}T07:10:00Z`, late_minutes: null, minutes_from_due: 10, rows: 100 + day, ...over };
};
const DELIVERIES: DeliveriesShown = {
  outcome: "deliveries_shown", feed_id: FEED_ID, window: "30", schedule: SCHEDULE, live_since: "2026-11-09T06:00:00Z",
  now: "2026-11-16T07:30:00Z", start: "2026-11-08T18:00:00Z", rows: [DAILY(9), DAILY(10)],
  unexpected: [{ load_id: "u1", received_at: "2026-11-14T10:00:00Z", reason: "no_delivery_was_due", status: "released" }],
  figures: { expected: 2, on_time: 2, late: 0, missing: 0, on_time_pct: 100, mean_late_minutes: null, streak: 2,
             next_expected: "2026-11-16T07:00:00Z", unexpected: 1 },
};
const DELIVERY_PARTS = ["deliveries-calendar", "deliveries-arrival", "deliveries-rows", "deliveries-table", "deliveries-unexpected"];

test("j: the Deliveries tab has its own index and five collapsible parts at heading level 4, and never a !", async () => {
  show(feedPage({ schedule: SCHEDULE }), OLIVE, {}, { [`GET /api/amaze/feeds/${FEED_ID}/deliveries?window=30`]: DELIVERIES });
  await screen.findByTestId("feed-index");
  fireEvent.click(screen.getByTestId("feed-tab-deliveries"));
  const index = await screen.findByTestId("deliveries-index");
  const names = within(index).queryAllByTestId(/^index-/).map((e) => e.getAttribute("data-testid")!.slice(6));
  expect(names).toEqual(DELIVERY_PARTS);
  const tab = screen.getByTestId("deliveries-tab");
  for (const name of DELIVERY_PARTS) {
    const part = within(tab).getByTestId(`section-${name}`);
    expect(part.querySelector("details > summary h4"), name).not.toBeNull();
    expect(within(tab).queryByTestId(`attention-${name}`), name).toBeNull();
    expect(part.querySelector('[aria-label="Action needed"]'), name).toBeNull();
  }
  fireEvent.click(within(tab).getByRole("button", { name: "Collapse all" }));
  expect((within(tab).getByTestId("section-deliveries-calendar").querySelector("details") as HTMLDetailsElement).open).toBe(false);
  fireEvent.click(within(index).getByTestId("index-deliveries-calendar"));
  expect((within(tab).getByTestId("section-deliveries-calendar").querySelector("details") as HTMLDetailsElement).open).toBe(true);
  expect(within(tab).queryByTestId("attention-deliveries-table")).toBeNull();
  expect(screen.queryByTestId("back-to-index")).toBeNull(); // not scrolled: nothing to go back to
});

test("j: Impact and Defects have no index, no collapsible section and no Back to index", async () => {
  show(feedPage({ schedule: SCHEDULE }), OLIVE, {}, {
    [`GET /api/amaze/feeds/${FEED_ID}/impact`]: { outcome: "no_impact", reason: "Nothing a consumer has is touched." },
    "GET /api/amaze/defects?feed=syn_test_feed": { defects: [], counts: {}, total: 0 } });
  await screen.findByTestId("feed-index");
  const rect = { top: -90, bottom: -50, left: 0, right: 1, width: 1, height: 40, x: 0, y: -90, toJSON: () => ({}) } as DOMRect;
  vi.spyOn(screen.getByTestId("feed-index"), "getBoundingClientRect").mockReturnValue(rect);
  fireEvent.scroll(window);
  await screen.findByTestId("back-to-index"); // on Overview, past the index
  for (const tab of ["impact", "defects"] as const) {
    fireEvent.click(screen.getByTestId(`feed-tab-${tab}`));
    const panel = document.getElementById(`feed-tabpanel-${tab}`) as HTMLElement;
    expect(panel.querySelector("nav, details"), tab).toBeNull();
    expect(screen.queryByTestId("back-to-index"), tab).toBeNull();
  }
});
