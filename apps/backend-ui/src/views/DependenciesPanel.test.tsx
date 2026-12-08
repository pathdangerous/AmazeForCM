import { cleanup, fireEvent, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { User } from "../api";
import { formatWhen } from "../theme";
import { FEED_ID, renderWithTheme, stubFetch, USERS } from "../test/fixtures";
import DependenciesPanel from "./DependenciesPanel";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Phase 7.32a, T4: "Depends on" in the feed page's Schedule section, the open wait, and the feeds that depend on this one.
const URL = `/api/amaze/feeds/${FEED_ID}/load-dependencies`;
const A = { feed_id: "a1", code: "syn_securities", name: "Securities" };
const C = { feed_id: "c1", code: "syn_positions", name: "Positions" };
const TEAM: User = { id: "dev-backend-team", display_name: "Blake Backend", email: "b@example.test", roles: ["backend_team"],
                     app: "backend" };
const STEWARD = USERS.find((u) => u.roles.includes("data_steward"))!;
const VERSION = { id: "v1", feed_id: FEED_ID, version: 1, created_at: "2026-12-05T08:00:00Z", decided_by: "dev-backend-team",
                  depends_on: [A] };
const WAIT = { id: "w1", feed_id: FEED_ID, business_date: "2026-12-06", waiting_on: [A], at: "2026-12-06T06:00:00Z" };
const SHOWN = { outcome: "dependencies_shown", feed_id: FEED_ID, current: VERSION, versions: [VERSION], dependents: [C],
                open_wait: WAIT, choices: [A, C] };
const NONE = { ...SHOWN, current: null, versions: [], dependents: [], open_wait: null };

function show(answer: unknown, me: User = TEAM, extra = {}) {
  const stub = stubFetch({ [`GET ${URL}`]: answer, ...extra });
  renderWithTheme(<DependenciesPanel feedId={FEED_ID} me={me} devUser={me.id} />, { env: "test" });
  return stub;
}

test("the panel says what the feed depends on, the open wait, and who depends on it", async () => {
  show(SHOWN);
  expect((await screen.findByTestId("deps-current")).textContent).toBe("Depends on: syn_securities");
  expect(screen.getByTestId("deps-wait").textContent).toBe(`Waiting for syn_securities since ${formatWhen(WAIT.at)}`);
  expect(screen.getByTestId("deps-dependents").textContent).toBe("Feeds that depend on this one: syn_positions");
});

test("no dependency and no wait say so; the backend team searches for a feed and saves a version", async () => {
  const saved = { outcome: "dependencies_saved", version: VERSION };
  const stub = show(NONE, TEAM, { [`POST ${URL}`]: saved });
  expect((await screen.findByTestId("deps-current")).textContent).toBe("Depends on: none");
  expect(screen.queryByTestId("deps-wait")).toBeNull();
  fireEvent.click(screen.getByTestId("deps-change"));
  const picker = screen.getByRole("combobox", { name: "Registered feeds" });
  fireEvent.click(picker);
  fireEvent.change(picker, { target: { value: "secur" } });
  expect(screen.queryByRole("option", { name: /positions/ })).toBeNull();
  fireEvent.click(screen.getByRole("option", { name: /syn_securities/ }));
  fireEvent.click(screen.getByTestId("deps-save"));
  expect((await screen.findByTestId("deps-note")).textContent).toBe("Saved as version 1.");
  const post = stub.mock.calls.find(([u, init]) => String(u) === URL && init?.method === "POST")!;
  expect(JSON.parse(post[1]?.body as string)).toEqual({ depends_on: ["a1"] });
});

test("a person who is not on the backend team reads it with no button", async () => {
  show(SHOWN, STEWARD);
  await screen.findByTestId("deps-current");
  expect(screen.queryByTestId("deps-change")).toBeNull();
});

test("a second choice keeps the existing dependency and posts both feed ids", async () => {
  const stub = show(SHOWN, TEAM, { [`POST ${URL}`]: { outcome: "dependencies_saved", version: { version: 2 } } });
  fireEvent.click(await screen.findByTestId("deps-change"));
  fireEvent.click(screen.getByRole("combobox", { name: "Registered feeds" }));
  fireEvent.click(screen.getByRole("option", { name: /syn_positions/ }));
  fireEvent.click(screen.getByTestId("deps-save"));
  await screen.findByTestId("deps-note");
  const post = stub.mock.calls.find(([, init]) => init?.method === "POST")!;
  expect(JSON.parse(post[1]?.body as string)).toEqual({ depends_on: ["a1", "c1"] });
});
