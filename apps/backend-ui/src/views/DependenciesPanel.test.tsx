import { cleanup, fireEvent, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { User } from "../api";
import { formatWhen } from "../theme";
import { FEED_ID, renderWithTheme, Reply, stubFetch, USERS } from "../test/fixtures";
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
  const picker = screen.getByRole("combobox", { name: "Runs after" });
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
  fireEvent.click(screen.getByRole("combobox", { name: "Runs after" }));
  fireEvent.click(screen.getByRole("option", { name: /syn_positions/ }));
  fireEvent.click(screen.getByTestId("deps-save"));
  await screen.findByTestId("deps-note");
  const post = stub.mock.calls.find(([, init]) => init?.method === "POST")!;
  expect(JSON.parse(post[1]?.body as string)).toEqual({ depends_on: ["a1", "c1"] });
});

// Phase 7.40, T4: Runs before (successors) is its own picker and save; below the pickers, the chain for today's business date.
const SUCC = `/api/amaze/feeds/${FEED_ID}/load-successors`;
const D = { feed_id: "d1", code: "syn_prices", name: "Prices" };
const CHAIN = { business_date: "2026-12-06",
  predecessors: [{ ...A, state: "held", load_id: "l1", received_at: "2026-12-06T06:31:00Z" }],
  successors: [{ ...C, state: "waiting", load_id: null, received_at: null },
               { ...D, state: "not_yet_arrived", load_id: null, received_at: null }] };

test("the backend team picks a feed in Runs before and saves; the post names the whole list", async () => {
  const stub = show({ ...SHOWN, choices: [A, C, D] }, TEAM,
                    { [`POST ${SUCC}`]: { outcome: "successors_saved", feed_id: FEED_ID, versions: [{ ...VERSION, feed_id: "d1" }] } });
  fireEvent.click(await screen.findByTestId("deps-change"));
  const before = screen.getByRole("combobox", { name: "Runs before" });
  fireEvent.click(before);
  fireEvent.change(before, { target: { value: "pric" } });
  fireEvent.click(screen.getByRole("option", { name: /syn_prices/ }));
  fireEvent.click(screen.getByTestId("deps-save-before"));
  expect((await screen.findByTestId("deps-note")).textContent).toBe("Saved: 1 feed now runs after this one changed.");
  const post = stub.mock.calls.find(([u, init]) => String(u) === SUCC && init?.method === "POST")!;
  expect(JSON.parse(post[1]?.body as string)).toEqual({ runs_before: ["c1", "d1"] });  // C was already a successor
});

test("a refused Runs before says why and nothing else changes", async () => {
  stubFetch({ [`GET ${URL}`]: SHOWN,
              [`POST ${SUCC}`]: new Reply(422, { detail: "That would make a cycle: syn_securities depends on x" }) });
  renderWithTheme(<DependenciesPanel feedId={FEED_ID} me={TEAM} devUser={TEAM.id} />, { env: "test" });
  fireEvent.click(await screen.findByTestId("deps-change"));
  fireEvent.click(screen.getByRole("combobox", { name: "Runs before" }));
  fireEvent.click(screen.getByRole("option", { name: /syn_securities/ }));
  fireEvent.click(screen.getByTestId("deps-save-before"));
  expect((await screen.findByTestId("deps-error")).textContent).toContain("cycle");
  expect(screen.queryByTestId("deps-note")).toBeNull();
});

test("the chain shows each predecessor and successor with its state for the business date", async () => {
  show({ ...SHOWN, chain: CHAIN }, STEWARD);
  const chain = await screen.findByTestId("deps-chain");
  expect(chain.textContent).toContain("2026-12-06");
  const rows = screen.getAllByTestId("deps-chain-row");
  expect(rows.map((r) => [r.getAttribute("data-direction"), r.getAttribute("data-state")])).toEqual([
    ["after", "held"], ["before", "waiting"], ["before", "not_yet_arrived"]]);
  expect(rows[0].textContent).toContain("syn_securities");
  expect(rows[0].textContent).toContain("Held");
  expect(rows[2].textContent).toContain("Not yet arrived");
});

test("no predecessor and no successor: no chain", async () => {
  show({ ...NONE, chain: { business_date: "2026-12-06", predecessors: [], successors: [] } });
  await screen.findByTestId("deps-current");
  expect(screen.queryByTestId("deps-chain")).toBeNull();
});

// Phase 7.41, T4 (plan, assumption 14): a feed may depend on external jobs. Runs after groups Feeds and External jobs (option
// values "job:<id>"); each job shows its owner team and today's report: finished at, failed at, or not reported.
const EOD = { job_id: "j1", code: "UPSTREAM_EOD", name: "Upstream end of day" };
const RISK = { job_id: "j2", code: "RISK_CALC", name: "Risk calc" };
const FX = { job_id: "j3", code: "FX_CLOSE", name: "FX close" };
const EOD_LINK = { ...EOD, owner_team_id: "t1", owner_team: "Upstream ops", today: "finished", at: "2026-12-06T05:40:00Z" };
const RISK_LINK = { ...RISK, owner_team_id: "t2", owner_team: "Risk IT", today: "failed", at: "2026-12-06T05:10:00Z" };
const FX_LINK = { ...FX, owner_team_id: "t1", owner_team: "Upstream ops", today: "not_reported", at: null };
const WITH_JOBS = { ...SHOWN, current: { ...VERSION, depends_on_jobs: [EOD, RISK] },
                    open_wait: { ...WAIT, waiting_on: [], waiting_on_jobs: [RISK] },
                    jobs: [EOD_LINK, RISK_LINK], job_choices: [FX_LINK, RISK_LINK, EOD_LINK] };

test("each job dependency shows its owner team and today's report; the wait names the job", async () => {
  show(WITH_JOBS, STEWARD);
  expect((await screen.findByTestId("deps-current")).textContent).toBe(
    "Depends on: syn_securities, external job UPSTREAM_EOD, external job RISK_CALC");
  const jobs = screen.getAllByTestId("deps-job");
  expect(jobs.map((j) => j.textContent)).toEqual([
    `External job UPSTREAM_EOD (Upstream ops): finished at ${formatWhen(EOD_LINK.at)}`,
    `External job RISK_CALC (Risk IT): failed at ${formatWhen(RISK_LINK.at)}`]);
  expect(jobs.map((j) => j.getAttribute("data-today"))).toEqual(["finished", "failed"]);
  expect(screen.getByTestId("deps-wait").textContent).toBe(`Waiting for external job RISK_CALC since ${formatWhen(WAIT.at)}`);
});

test("Runs after groups Feeds and External jobs; a job is picked and posted in depends_on_jobs", async () => {
  const stub = show({ ...SHOWN, jobs: [], job_choices: [FX_LINK, RISK_LINK, EOD_LINK] }, TEAM,
                    { [`POST ${URL}`]: { outcome: "dependencies_saved", version: { version: 2 } } });
  fireEvent.click(await screen.findByTestId("deps-change"));
  fireEvent.click(screen.getByRole("combobox", { name: "Runs after" }));
  expect(screen.getByText("Feeds")).toBeTruthy();
  expect(screen.getByText("External jobs")).toBeTruthy();
  expect(screen.getByRole("option", { name: "FX_CLOSE (Upstream ops): not reported" })).toBeTruthy();
  expect(screen.getByRole("option", { name: `RISK_CALC (Risk IT): failed at ${formatWhen(RISK_LINK.at)}` })).toBeTruthy();
  fireEvent.click(screen.getByRole("option", { name: `UPSTREAM_EOD (Upstream ops): finished at ${formatWhen(EOD_LINK.at)}` }));
  fireEvent.click(screen.getByTestId("deps-save"));
  await screen.findByTestId("deps-note");
  const post = stub.mock.calls.find(([, init]) => init?.method === "POST")!;
  expect(JSON.parse(post[1]?.body as string)).toEqual({ depends_on: ["a1"], depends_on_jobs: ["j1"] });
});

test("a job not reported today says so; Runs before offers feeds only", async () => {
  show({ ...SHOWN, current: { ...VERSION, depends_on_jobs: [FX] }, jobs: [FX_LINK], job_choices: [FX_LINK] });
  expect((await screen.findByTestId("deps-job")).textContent).toBe("External job FX_CLOSE (Upstream ops): not reported");
  fireEvent.click(screen.getByTestId("deps-change"));
  fireEvent.click(screen.getByRole("combobox", { name: "Runs before" }));
  expect(screen.queryByRole("option", { name: /FX_CLOSE/ })).toBeNull();
});
