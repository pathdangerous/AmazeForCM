import { cleanup, fireEvent, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { User } from "../api";
import { FEED_ID, renderWithTheme, Reply, stubFetch, USERS } from "../test/fixtures";
import MasterSourcePanel from "./MasterSourcePanel";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Phase 7.37a, T2: a feed marked as the Bloomberg security master source, in the feed page's Schedule section and the
// onboarding's Schedule & SLA step. A person's setting (backend team); every backend role reads it.
const URL = `/api/amaze/feeds/${FEED_ID}/master-source`;
const TEAM: User = { id: "dev-backend-team", display_name: "Blake Backend", email: "b@example.test", roles: ["backend_team"],
                     app: "backend" };
const STEWARD = USERS.find((u) => u.roles.includes("data_steward"))!;
const MARKED = { id: "m1", feed_id: FEED_ID, version: 1, created_at: "2026-12-07T08:00:00Z", decided_by: "dev-backend-team",
                 kind: "security_master", provider: "bloomberg" };
const CLEARED = { ...MARKED, id: "m2", version: 2, kind: null, provider: null };
const SOURCE = { outcome: "master_source_shown", feed_id: FEED_ID, current: MARKED, versions: [MARKED] };
const NONE = { outcome: "master_source_shown", feed_id: FEED_ID, current: null, versions: [] };

function show(answer: unknown, me: User = TEAM, extra = {}) {
  const stub = stubFetch({ [`GET ${URL}`]: answer, ...extra });
  renderWithTheme(<MasterSourcePanel feedId={FEED_ID} me={me} devUser={me.id} />);
  return stub;
}

function posted(stub: ReturnType<typeof stubFetch>) {
  const post = stub.mock.calls.find(([u, init]) => String(u) === URL && init?.method === "POST")!;
  return JSON.parse(post[1]?.body as string);
}

test("a steward reads the setting and has no button", async () => {
  show(SOURCE, STEWARD);
  expect((await screen.findByTestId("master-source-current")).textContent)
    .toBe("Master source: the Bloomberg security master source (version 1).");
  expect(screen.queryByTestId("master-source-mark")).toBeNull();
  expect(screen.queryByTestId("master-source-clear")).toBeNull();
});

test("the backend team marks a feed as the Bloomberg security master source", async () => {
  const stub = show(NONE, TEAM, { [`POST ${URL}`]: { outcome: "master_source_saved", version: MARKED } });
  expect((await screen.findByTestId("master-source-current")).textContent).toBe("Master source: not a master source.");
  fireEvent.click(screen.getByTestId("master-source-mark"));
  expect((await screen.findByTestId("master-source-note")).textContent).toBe("Saved as version 1.");
  expect(posted(stub)).toEqual({ kind: "security_master", provider: "bloomberg" });
});

test("the backend team clears it", async () => {
  const stub = show(SOURCE, TEAM, { [`POST ${URL}`]: { outcome: "master_source_saved", version: CLEARED } });
  fireEvent.click(await screen.findByTestId("master-source-clear"));
  expect((await screen.findByTestId("master-source-note")).textContent).toBe("Saved as version 2.");
  expect(posted(stub)).toEqual({ kind: null, provider: null });
});

test("the backend team marks a feed as the Refinitiv security master source (7.37c)", async () => {
  const rft = { ...MARKED, provider: "refinitiv" };
  const stub = show(NONE, TEAM, { [`POST ${URL}`]: { outcome: "master_source_saved", version: rft } });
  fireEvent.click(await screen.findByTestId("master-source-mark-refinitiv"));
  expect((await screen.findByTestId("master-source-note")).textContent).toBe("Saved as version 1.");
  expect(posted(stub)).toEqual({ kind: "security_master", provider: "refinitiv" });
});

test("a Refinitiv source says so", async () => {
  show({ ...SOURCE, current: { ...MARKED, provider: "refinitiv" } }, STEWARD);
  expect((await screen.findByTestId("master-source-current")).textContent)
    .toBe("Master source: the Refinitiv security master source (version 1).");
});

test("a second source is refused with the server's words", async () => {
  const detail = "syn_bbg_one is already the bloomberg security master source: only one feed can be. Clear it there first.";
  show(NONE, TEAM, { [`POST ${URL}`]: new Reply(409, { detail }) });
  fireEvent.click(await screen.findByTestId("master-source-mark"));
  expect((await screen.findByTestId("master-source-error")).textContent).toBe(`Not now: ${detail}`);
});
