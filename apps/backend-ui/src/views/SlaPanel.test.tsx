import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { SlaConfigT, User } from "../api";
import { FEED_ID, renderWithTheme, stubFetch, USERS } from "../test/fixtures";
import SlaPanel from "./SlaPanel";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Phase 7.39, T4: the same table in onboarding and on the feed page.
const URL = `/api/amaze/feeds/${FEED_ID}/sla`;
const PEOPLE = { "dev-exceptions": "Eden Exceptions", "dev-operator": "Olive Operator", "dev-backend-team": "Blake Backend" };
const BACKEND = ["dev-backend-team", "dev-operator", "dev-exceptions"];
const EDEN: User = { id: "dev-exceptions", display_name: "Eden Exceptions", email: "e@example.test",
                     roles: ["exception_manager", "operations"], app: "backend" };
const STEWARD = USERS.find((u) => u.roles.includes("data_steward"))!;
const catalogue = [
  { code: "load_failed", name: "Load failed", notifies: true, sla_kind: "at_outcome" },
  { code: "waiting_for_file", name: "Waiting for file", notifies: true, sla_kind: "wait_period" },
  { code: "running_long", name: "Running long", notifies: true, sla_kind: "minutes" },
  { code: "success", name: "Success", notifies: false, sla_kind: "none" },
];
const teams = [{ team_id: "a", name: "Operations", side: "receiver", group_email: "ops@example.test" },
               { team_id: "b", name: "Vendor", side: "sender" }];
const empty = { outcome: "sla_not_set", catalogue, teams, wait_minutes: 20, arrived_not_loaded: true, backend_users: BACKEND };
const first = { level: 1, after: 0, side: "receiver" as const, team_id: "a", channels: ["in_app" as const], impact: null };
const current: SlaConfigT = { id: "c", feed_id: FEED_ID, version: 2, created_at: "2026-12-04T09:00:00Z", decided_by: EDEN.id,
  events: [{ event: "load_failed", sla_minutes: null, ladder: [first] }] };
const shown = { ...empty, outcome: "sla_shown", current, counts: { failed: 1 }, breaches: [{ id: "b", event: "failed",
  opened_at: current.created_at, line: "SLA failed open at level 1", sends: [{ side: "sender", level: 1, recipients: [],
    sent_at: current.created_at, contacts: [{ name: "Pat", channel: "external_pending", email: "pat@example.test" }] }] }] };
function show(answer: unknown = empty, me = EDEN, kind = "recurring") {
  const stub = stubFetch({ [`GET ${URL}`]: answer, [`POST ${URL}`]: { outcome: "sla_saved", sla: current } });
  renderWithTheme(<SlaPanel feedId={FEED_ID} me={me} devUser={me.id} people={PEOPLE} scheduleKind={kind} />, { env: "test" });
  return stub;
}
const get = screen.getByTestId;
const change = (id: string, value: string) => fireEvent.change(get(id), { target: { value } });
function pick(id: string, name: string) {
  fireEvent.click(get(id));
  fireEvent.click(screen.getByRole("option", { name }));
  fireEvent.keyDown(get(id), { key: "Escape" });
}
test("empty state explains how to start; one-time feeds omit wait events and success", async () => {
  show(empty, EDEN, "one_time");
  expect((await screen.findByTestId("sla-not-set")).textContent).toContain("Set SLA");
  expect(get("sla-arrived").textContent).toContain("not loaded");
  fireEvent.click(get("sla-change"));
  fireEvent.click(get("sla-event"));
  expect(screen.getAllByRole("option").map(o => o.textContent)).toEqual(["Load failed", "Running long"]);
});
test("read-only table keeps old sends, provider contacts, counts and the monitoring line", async () => {
  show(shown, STEWARD);
  expect((await screen.findByTestId("sla-table")).textContent).toContain("Operations");
  expect(screen.getAllByRole("columnheader").map(h => h.textContent)).toEqual(["Event", "SLA", "Level", "After", "Side", "Team", "Channel", "Impact"]);
  expect(get("sla-breach").textContent).toContain("SLA failed open at level 1");
  expect(get("sla-send").textContent).toContain("Pat (external, not sent: pat@example.test)");
  expect(get("sla-counts").textContent).toContain("failed 1");
  expect(screen.queryByTestId("sla-change")).toBeNull();
});
test("event, team, channel, level and provider side save as rows and reload", async () => {
  const stub = show();
  fireEvent.click(await screen.findByTestId("sla-change"));
  pick("sla-event", "Load failed");
  expect(get("sla-errors").textContent).toContain("Choose a team");
  pick("load_failed-0-team", "Operations");
  pick("load_failed-0-channel", "Email");
  fireEvent.click(get("load_failed-add"));
  expect(get("sla-errors").textContent).toContain("impact");
  expect((get("sla-save") as HTMLButtonElement).disabled).toBe(true);
  change("load_failed-1-after", "0");
  expect(get("sla-errors").textContent).toContain("more minutes");
  change("load_failed-1-after", "30");
  change("load_failed-1-impact", "Pricing stops");
  pick("load_failed-1-team", "Operations");
  fireEvent.click(get("load_failed-add"));
  pick("load_failed-2-side", "Provider side");
  pick("load_failed-2-team", "Vendor");
  fireEvent.click(get("sla-save"));
  expect((await screen.findByTestId("sla-note")).textContent).toBe("Saved as version 2.");
  const post = stub.mock.calls.find(([,init]) => init?.method === "POST")!;
  expect(JSON.parse(post[1]?.body as string)).toEqual({ events: [{ event: "load_failed", sla_minutes: null, ladder: [
    { ...first, channels: ["in_app", "email"] }, { ...first, level: 2, after: 30, impact: "Pricing stops" },
    { ...first, side: "sender", team_id: "b" }] }] });
  await waitFor(() => expect(stub.mock.calls.length).toBe(3));
});
test("running long needs minutes, wait is read-only and configured events are excluded", async () => {
  show();
  fireEvent.click(await screen.findByTestId("sla-change"));
  pick("sla-event", "Running long");
  pick("running_long-0-team", "Operations");
  expect(get("sla-errors").textContent).toContain("1440");
  change("running_long-minutes", "45");
  expect(screen.queryByTestId("sla-errors")).toBeNull();
  fireEvent.click(get("sla-event"));
  expect(screen.queryByRole("option", { name: "Running long" })).toBeNull();
  fireEvent.click(screen.getByRole("option", { name: "Waiting for file" }));
  expect(get("sla-table").textContent).toContain("20 min");
});

test("edit checks channel addresses, duplicate teams and the four-level limit on each side", async () => {
  show(shown);
  fireEvent.click(await screen.findByTestId("sla-change"));
  pick("load_failed-0-channel", "SMS");
  expect(get("sla-errors").textContent).toContain("no on-call number");
  fireEvent.click(screen.getByRole("button", { name: "Add team" }));
  pick("load_failed-1-team", "Operations");
  expect(get("sla-errors").textContent).toContain("Choose each team once");
  fireEvent.click(screen.getByRole("button", { name: "Remove Load failed, row 2" }));
  for (let i = 0; i < 7; i++) fireEvent.click(get("load_failed-add"));
  expect((get("load_failed-add") as HTMLButtonElement).disabled).toBe(true);
  expect((get("load_failed-4-side") as HTMLInputElement).value).toBe("Provider side");
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(screen.queryByTestId("sla-errors")).toBeNull();
  expect(get("sla-table").textContent).not.toContain("SMS");
});
