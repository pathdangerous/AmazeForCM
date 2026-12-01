import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { FeedPage, FeedScheduleT, User } from "../api";
import { FEED_ID, feedPage, feedRoutes, PEOPLE, renderWithTheme, stubFetch } from "../test/fixtures";
import FeedView from "./FeedView";

// Phase 7.28b: the facts the "!" marks lacked now come with the feed page answer (who asked for a mapping, the feed's pending
// glossary proposals, whether a stored file waits, what waits on each role across every held load, the open defects of each
// person). The mark is still only for the CURRENT user, and only when they can take the decision now.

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
const LIVE = { id: "g", created_at: AT, feed_id: FEED_ID, version: 1, proposal_id: "p", approved_by: "dev-data-owner",
               mapping_ids: [], rule_ids: [], test_load_id: "t", hypercare_until: AT };

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
  localStorage.clear();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

type Props = Partial<Parameters<typeof FeedView>[0]>;
function props(user: User, over: Props = {}): Parameters<typeof FeedView>[0] {
  return {
    feedId: FEED_ID, devUser: user.id, me: user, people: NAMES, canAct: user.roles.includes("backend_team"),
    canRun: false, canMap: user.roles.includes("data_steward"), changed: 0, onChange: () => undefined, fourEyes: true, ...over };
}
function show(page: FeedPage, user: User, over: Props = {}, extra: Record<string, unknown> = {}) {
  stubFetch({ ...feedRoutes(page, user), ...extra });
  return renderWithTheme(<FeedView {...props(user, over)} />);
}

// A page that changes between reads: `now.page` is what the next read answers; the "Refetch" button reads again.
function showChanging(first: FeedPage, user: User, extra: Record<string, unknown> = {}) {
  const now = { page: first };
  const routes = { ...feedRoutes(first, user), ...extra };
  Object.defineProperty(routes, `GET /api/amaze/feeds/${FEED_ID}`, { get: () => now.page, enumerable: true });
  stubFetch(routes);
  function Harness() {
    const [changed, setChanged] = useState(0);
    return (
      <>
        <button data-testid="refetch" onClick={() => setChanged((c) => c + 1)}>Refetch</button>
        <FeedView {...props(user, { changed, onChange: () => setChanged((c) => c + 1) })} />
      </>
    );
  }
  renderWithTheme(<Harness />);
  return now;
}

const withPending = (over: { origin: "agent" | "manual"; requested_by: string | null }, base: Partial<FeedPage> = {}) => feedPage({
  schedule: SCHEDULE,
  columns: feedPage().columns.map((c) => c.name === "qty" && c.pending
    ? { ...c, pending: { ...c.pending, ...over } } : c), ...base });

// ---- a. a mapping the steward asked for himself

test("a: a steward who pressed Request on a column still gets a ! on Mapping, with four-eyes on or off, and Approve is enabled", async () => {
  const own = withPending({ origin: "manual", requested_by: OLIVE.id });
  show(own, OLIVE, { fourEyes: true });
  expect(await screen.findByTestId("attention-mapping")).toBeTruthy();
  expect(screen.getByTestId("tab-attention-overview")).toBeTruthy();
  await waitFor(() => expect((screen.getByTestId("approve-mapping") as HTMLButtonElement).disabled).toBe(false));
  cleanup();

  show(own, OLIVE, { fourEyes: false });
  expect(await screen.findByTestId("attention-mapping")).toBeTruthy();
});

test("a: a request somebody else made, and one the agent made, give the steward a ! with four-eyes on", async () => {
  show(withPending({ origin: "manual", requested_by: "dev-backend-team" }), OLIVE);
  expect(await screen.findByTestId("attention-mapping")).toBeTruthy();
  cleanup();
  show(withPending({ origin: "agent", requested_by: null }), OLIVE);
  expect(await screen.findByTestId("attention-mapping")).toBeTruthy();
});

// ---- b. a pending glossary proposal

const glossaryWaiting = () => feedPage({ schedule: SCHEDULE, pending_glossary: [
  { proposal_id: "gp-1", column: "coupon", required_approver_roles: ["glossary_owner"], decisions: [] }] });

test("b: a pending glossary proposal gives Olive (glossary_owner) a ! on Glossary builder, and Eden none", async () => {
  show(glossaryWaiting(), OLIVE);
  expect(await screen.findByTestId("attention-glossary-builder")).toBeTruthy();
  expect(screen.getByTestId("tab-attention-overview")).toBeTruthy();
  cleanup();
  show(glossaryWaiting(), EDEN);
  await screen.findByTestId("index-glossary-builder");
  expect(screen.queryByTestId("attention-glossary-builder")).toBeNull();
});

test("b: four-eyes: a glossary proposal the user already decided a step of is not theirs again; none pending, no !", async () => {
  const decided = feedPage({ schedule: SCHEDULE, pending_glossary: [
    { proposal_id: "gp-1", column: "coupon", required_approver_roles: ["data_steward", "glossary_owner"],
      decisions: [{ id: "d", created_at: AT, step: 1, role: "data_steward", decided_by: OLIVE.id, decision: "approved", note: null }] }] });
  show(decided, OLIVE, { fourEyes: true });
  await screen.findByTestId("index-glossary-builder");
  expect(screen.queryByTestId("attention-glossary-builder")).toBeNull();
  cleanup();
  show(feedPage({ schedule: SCHEDULE }), OLIVE);
  await screen.findByTestId("index-glossary-builder");
  expect(screen.queryByTestId("attention-glossary-builder")).toBeNull();
});

// ---- c. a stored file waits to be loaded

test("c: after Olive stores v2, Eden sees a ! on Loads; after Load now it is gone; Olive never sees it", async () => {
  const idle = feedPage({ schedule: SCHEDULE, go_live: { latest: LIVE, hypercare_active: true, pending_summary: null } });
  const stored = { ...idle, stored_file_waiting: true };
  const now = showChanging(idle, EDEN, { [`POST /api/amaze/feeds/${FEED_ID}/loads`]: { result: { fetch: "fetched", load: "released" } } });
  await screen.findByTestId("index-loads");
  expect(screen.queryByTestId("attention-loads")).toBeNull(); // nothing stored yet

  now.page = stored; // Olive stores v2: the next read of the page says a file waits
  fireEvent.click(screen.getByTestId("refetch"));
  expect(await screen.findByTestId("attention-loads")).toBeTruthy();
  expect(screen.getByTestId("tab-attention-overview")).toBeTruthy();

  now.page = idle; // Load now fetched it: the page says nothing waits
  fireEvent.click(screen.getByTestId("load-now"));
  await waitFor(() => expect(screen.queryByTestId("attention-loads")).toBeNull());
  cleanup();

  show(stored, OLIVE); // Olive has no operations role
  await screen.findByTestId("index-loads");
  expect(screen.queryByTestId("attention-loads")).toBeNull();
});

test("c: a file waits but the feed has no go-live: Load now is not there, so no !", async () => {
  show(feedPage({ schedule: SCHEDULE, stored_file_waiting: true }), EDEN);
  await screen.findByTestId("index-loads");
  expect(screen.queryByTestId("attention-loads")).toBeNull();
});

// ---- d. two held loads

const COUNTS = [
  { load_id: "load-1", received_at: AT, status: "held", purpose: "scheduled", rows: 10, flagged_rows: 2, exceptions: 2 },
  { load_id: "load-2", received_at: "2026-11-19T09:00:00Z", status: "held", purpose: "scheduled", rows: 12, flagged_rows: 3, exceptions: 3 },
];
const loadView = (id: string, group: object) => ({ load_id: id, feed_id: FEED_ID, status: "held", can_fix: true, rows: 10,
  flagged_rows: 2, exceptions: 2, total_groups: 1, limit: 50, offset: 0, groups: [group] });
const OPEN_GROUP = { group_key: "g1", rule_key: "qty_positive", description: null, elements: ["volume"], pattern: "9", exceptions: 2,
                     samples: [], state: "open", fix: null };
const HELD_ROUTES = {
  [`GET /api/amaze/feeds/${FEED_ID}/exceptions`]: COUNTS,
  "GET /api/amaze/loads/load-1/exceptions?offset=0": loadView("load-1", { ...OPEN_GROUP, state: "waived", fix: null }), // nothing open here
  "GET /api/amaze/loads/load-2/exceptions?offset=0": loadView("load-2", OPEN_GROUP),
};

test("d: two held loads: the ! shows for Eden even when the load without the open group is the one selected", async () => {
  const waits = [{ role: "exception_manager", person: null, decided_by: [], groups: 1 }];
  show(feedPage({ schedule: SCHEDULE, exception_waits: waits }), EDEN, {}, HELD_ROUTES);
  expect(await screen.findByTestId("attention-exceptions")).toBeTruthy();
  const select = (await screen.findByTestId("exceptions-load")) as HTMLSelectElement;
  fireEvent.change(select, { target: { value: "load-1" } }); // the other load: its view shows nothing open
  await waitFor(() => expect(select.value).toBe("load-1"));
  expect(screen.getByTestId("attention-exceptions")).toBeTruthy();
  fireEvent.change(select, { target: { value: "load-2" } });
  expect(screen.getByTestId("attention-exceptions")).toBeTruthy();
});

test("d: a wait is for its role only, the owner's waiver for the registered owner only, and four-eyes where it records who decided", async () => {
  const owner = [{ role: "data_owner", person: OLIVE.id, decided_by: [EDEN.id], groups: 1 }];
  show(feedPage({ schedule: SCHEDULE, exception_waits: owner }), OLIVE, {}, HELD_ROUTES);
  expect(await screen.findByTestId("attention-exceptions")).toBeTruthy(); // Olive is the registered owner
  cleanup();

  show(feedPage({ schedule: SCHEDULE, exception_waits: [{ ...owner[0], person: "dev-somebody-else" }] }), OLIVE, {}, HELD_ROUTES);
  await screen.findByTestId("index-exceptions");
  expect(screen.queryByTestId("attention-exceptions")).toBeNull(); // holds the role, is not the owner
  cleanup();

  show(feedPage({ schedule: SCHEDULE, exception_waits: [{ ...owner[0], decided_by: [OLIVE.id] }] }), OLIVE, {}, HELD_ROUTES);
  await screen.findByTestId("index-exceptions");
  expect(screen.queryByTestId("attention-exceptions")).toBeNull(); // four-eyes: she decided the earlier step herself
  cleanup();

  show(feedPage({ schedule: SCHEDULE, exception_waits: [{ ...owner[0], decided_by: [OLIVE.id] }] }), OLIVE, { fourEyes: false },
       HELD_ROUTES);
  expect(await screen.findByTestId("attention-exceptions")).toBeTruthy();
  cleanup();

  show(feedPage({ schedule: SCHEDULE, exception_waits: [{ role: "exception_manager", person: null, decided_by: [], groups: 3 }] }),
       OLIVE, {}, HELD_ROUTES);
  await screen.findByTestId("index-exceptions");
  expect(screen.queryByTestId("attention-exceptions")).toBeNull(); // Olive is not an exception manager
});

// ---- e. a defect assigned to the user

test("e: a defect assigned to Eden gives Eden a ! on the Defects tab, not Olive; closing it removes the !", async () => {
  const assigned = feedPage({ schedule: SCHEDULE, open_defects_by_assignee: { [EDEN.id]: 1 } });
  const closed = feedPage({ schedule: SCHEDULE, open_defects_by_assignee: {} });
  const now = showChanging(assigned, EDEN);
  expect(await screen.findByTestId("tab-attention-defects")).toBeTruthy();
  expect(screen.getByTestId("feed-tab-defects").querySelector('[aria-label="Action needed"]')).not.toBeNull();
  expect(screen.queryByTestId("tab-attention-overview")).toBeNull(); // the Defects ! is the tab's own
  now.page = closed;
  fireEvent.click(screen.getByTestId("refetch"));
  await waitFor(() => expect(screen.queryByTestId("tab-attention-defects")).toBeNull());
  cleanup();

  show(assigned, OLIVE);
  await screen.findByTestId("feed-index");
  expect(screen.queryByTestId("tab-attention-defects")).toBeNull();
});
