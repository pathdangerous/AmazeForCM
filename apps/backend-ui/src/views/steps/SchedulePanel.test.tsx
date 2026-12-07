import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { User } from "../../api";
import { FEED_ID, renderWithTheme, stepInputs, stubFetch, workspace } from "../../test/fixtures";
import SchedulePanel from "./SchedulePanel";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Phase 7.31b, T3: the onboarding's Schedule & SLA step shows the feed page's own settings (schedule, SLA, load dependencies,
// file-name pattern, stakeholders) on the same endpoints, and says what is not set.
const OLIVE: User = { id: "dev-operator", display_name: "Olive Operator", email: "o@example.test", app: "backend",
                      roles: ["backend_team", "data_owner", "data_steward", "checker", "glossary_owner"] };
const BASE = `/api/amaze/feeds/${FEED_ID}`;
const SCHEDULE = { id: "s1", feed_id: FEED_ID, version: 1, created_at: "2026-12-07T09:00:00Z", decided_by: "dev-operator",
  kind: "recurring", frequency: "business_days", weekday: null, day_of_month: null, expected_time: "07:00:00",
  grace_minutes: 60, timezone: "UTC", notify_owner: true, note: null };
const ROUTES = {
  [`GET ${BASE}/schedule`]: { current: SCHEDULE, versions: [SCHEDULE] },
  [`GET ${BASE}/sla`]: { outcome: "sla_not_set", feed_id: FEED_ID, arrived_not_loaded: false, backend_users: ["dev-operator"],
                         contacts: [] },
  [`GET ${BASE}/load-dependencies`]: { outcome: "dependencies_shown", feed_id: FEED_ID, current: null, versions: [],
                                       dependents: [], open_wait: null, choices: [] },
  [`GET ${BASE}/file-pattern`]: { outcome: "file_pattern_shown", feed_id: FEED_ID, current: null, versions: [], not_matching: [] },
  [`GET ${BASE}/stakeholders`]: { outcome: "stakeholders_not_set", feed_id: FEED_ID, contacts: [],
                                  users: ["dev-operator", "dev-requester"] },
};
const PEOPLE = { "dev-operator": "Olive Operator", "dev-requester": "Riley Requester" };

function show(notSet: string[], onChanged = vi.fn(), extra = {}) {
  const ws = workspace("schedule", "ready", { items: [], inputs: stepInputs({ not_set: notSet }) });
  const stub = stubFetch({ ...ROUTES, ...extra });
  renderWithTheme(<SchedulePanel ws={ws} me={OLIVE} devUser={OLIVE.id} people={PEOPLE} onChanged={onChanged} />);
  return stub;
}

test("the step shows the five parts of the feed page and says what is not set", async () => {
  show(["SLA", "Load dependencies", "File-name pattern", "Stakeholders"]);
  expect(screen.getByTestId("schedule-step-not-set").textContent).toBe(
    "Not set yet: SLA, Load dependencies, File-name pattern, Stakeholders. Only the schedule is needed to go on.");
  expect((await screen.findByTestId("schedule-current")).textContent).toContain("Recurring");
  for (const id of ["sla-panel", "deps-panel", "pattern-panel", "stakeholders-panel"]) {
    expect(await screen.findByTestId(id)).toBeTruthy();
  }
});

test("with everything set it says so", async () => {
  show([]);
  expect(screen.getByTestId("schedule-step-not-set").textContent).toBe("Everything in this step is set.");
});

test("a saved part asks the workspace to read again, so the list and Approve & next follow", async () => {
  const onChanged = vi.fn();
  const saved = { outcome: "stakeholders_saved", stakeholders: { id: "k1", feed_id: FEED_ID, version: 1, users: ["dev-requester"],
                  contacts: [], decided_by: "dev-operator", created_at: "2026-12-07T09:05:00Z" } };
  show(["Stakeholders"], onChanged, { [`POST ${BASE}/stakeholders`]: saved });
  fireEvent.click(await screen.findByTestId("stakeholders-change"));
  fireEvent.click(screen.getByTestId("stakeholder-user-dev-requester"));
  fireEvent.click(screen.getByTestId("stakeholders-save"));
  await waitFor(() => expect(onChanged).toHaveBeenCalled());
});
