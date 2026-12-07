import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { SlaConfigT, User } from "../api";
import { FEED_ID, renderWithTheme, stubFetch, USERS } from "../test/fixtures";
import SlaPanel from "./SlaPanel";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Phase 7.31, T4: the "SLA and escalation" panel of the feed page's Schedule section.
const URL = `/api/amaze/feeds/${FEED_ID}/sla`;
const PEOPLE = { "dev-exceptions": "Eden Exceptions", "dev-operator": "Olive Operator", "dev-backend-team": "Blake Backend" };
const BACKEND = ["dev-backend-team", "dev-operator", "dev-exceptions"];
const EDEN: User = { id: "dev-exceptions", display_name: "Eden Exceptions", email: "e@example.test",
                     roles: ["exception_manager", "operations"], app: "backend" };
const STEWARD = USERS.find((u) => u.roles.includes("data_steward"))!;
const CONFIG: SlaConfigT = {
  id: "c1", feed_id: FEED_ID, version: 1, created_at: "2026-12-04T09:00:00Z", decided_by: "dev-exceptions", note: null,
  late: [], running_long: [], running_long_minutes: null,
  failed: [{ level: 1, minutes: 0, recipients: ["dev-exceptions"] }, { level: 2, minutes: 1, recipients: ["dev-operator"] }],
};
const BREACH = {
  id: "b1", feed_id: FEED_ID, event: "failed", due_at: null, load_id: "l1", breached_at: "2026-12-04T10:00:00Z",
  opened_at: "2026-12-04T10:00:30Z", detail: "The scheduled load received 2026-12-04 09:58 UTC was held.", closed_at: null,
  closed_reason: null, sends: [{ level: 1, recipients: ["dev-exceptions"], sent_at: "2026-12-04T10:00:30Z" },
                               { level: 2, recipients: ["dev-operator"], sent_at: "2026-12-04T10:01:30Z" }],
};
const SHOWN = { outcome: "sla_shown", feed_id: FEED_ID, current: CONFIG, versions: [CONFIG], breaches: [BREACH],
                counts: { late: 0, failed: 1, running_long: 0 }, arrived_not_loaded: false, backend_users: BACKEND };
const NOT_SET = { outcome: "sla_not_set", feed_id: FEED_ID, arrived_not_loaded: true, backend_users: BACKEND };

function show(answer: unknown, me = EDEN, scheduleKind: string | null = "recurring", extra = {}) {
  const stub = stubFetch({ [`GET ${URL}`]: answer, ...extra });
  renderWithTheme(<SlaPanel feedId={FEED_ID} me={me} devUser={me.id} people={PEOPLE} scheduleKind={scheduleKind} />);
  return stub;
}

test("the ladder in force is written per event, with the breaches of 30 days and their levels sent", async () => {
  show(SHOWN);
  expect((await screen.findByTestId("sla-current-failed")).textContent).toBe(
    "Failed: level 1 Eden Exceptions at 0 min; level 2 Olive Operator at 1 min");
  expect(screen.getByTestId("sla-current-late").textContent).toBe("Late: off");
  expect(screen.getByTestId("sla-counts").textContent).toBe("Last 30 days: late 0, failed 1, running long 0");
  const breach = screen.getByTestId("sla-breach");
  expect(breach.textContent).toContain("Failed");
  expect(breach.textContent).toContain("open");
  expect(breach.textContent).toContain("Level 1 to Eden Exceptions");
  expect(breach.textContent).toContain("Level 2 to Olive Operator");
});

test("no SLA says so, and a file that arrived and is not loaded is shown as such", async () => {
  show(NOT_SET);
  expect((await screen.findByTestId("sla-not-set")).textContent).toBe("No SLA set: nobody is paged.");
  expect(screen.getByTestId("sla-arrived").textContent).toBe("A file has arrived and is not loaded yet.");
  expect(screen.getByTestId("sla-change").textContent).toBe("Set SLA");
});

test("a person who may not set it reads it with no button", async () => {
  show(SHOWN, STEWARD);
  await screen.findByTestId("sla-current-failed");
  expect(screen.queryByTestId("sla-change")).toBeNull();
});

test("the form builds a ladder with native inputs and posts it; the panel reads again", async () => {
  const saved = { outcome: "sla_saved", sla: { ...CONFIG, version: 2 } };
  const stub = show(NOT_SET, EDEN, "one_time", { [`POST ${URL}`]: saved });
  fireEvent.click(await screen.findByTestId("sla-change"));
  expect((screen.getByTestId("sla-late-add") as HTMLButtonElement).disabled).toBe(true); // a one-time feed has no late event
  fireEvent.click(screen.getByTestId("sla-failed-add"));
  const level1 = screen.getByTestId("sla-failed-level-1-minutes") as HTMLInputElement;
  expect(level1.type).toBe("number");
  expect(level1.disabled).toBe(true); // level 1 is at 0 minutes
  expect((screen.getByTestId("sla-save") as HTMLButtonElement).disabled).toBe(true); // no recipient yet
  expect(screen.getByTestId("sla-errors").textContent).toContain("Failed level 1: choose at least one person");
  const eden = screen.getByTestId("sla-failed-level-1-user-dev-exceptions") as HTMLInputElement;
  expect(eden.type).toBe("checkbox");
  fireEvent.click(eden);
  fireEvent.click(screen.getByTestId("sla-failed-add"));
  fireEvent.click(screen.getByTestId("sla-failed-level-2-user-dev-operator"));
  fireEvent.change(screen.getByTestId("sla-failed-level-2-minutes"), { target: { value: "1" } });
  await waitFor(() => expect((screen.getByTestId("sla-save") as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(screen.getByTestId("sla-save"));
  expect((await screen.findByTestId("sla-note")).textContent).toBe("Saved as version 2.");
  const post = stub.mock.calls.find(([u, init]) => String(u) === URL && init?.method === "POST")!;
  expect(JSON.parse(post[1]?.body as string)).toEqual({
    late: [], running_long: [], running_long_minutes: null,
    failed: [{ level: 1, minutes: 0, recipients: ["dev-exceptions"] }, { level: 2, minutes: 1, recipients: ["dev-operator"] }],
  });
  expect(stub.mock.calls.filter(([u, init]) => String(u) === URL && (init?.method ?? "GET") === "GET").length).toBe(2);
});

test("the form refuses minutes that do not increase and running long without its minutes", async () => {
  show(NOT_SET);
  fireEvent.click(await screen.findByTestId("sla-change"));
  fireEvent.click(screen.getByTestId("sla-failed-add"));
  fireEvent.click(screen.getByTestId("sla-failed-level-1-user-dev-exceptions"));
  fireEvent.click(screen.getByTestId("sla-failed-add"));
  fireEvent.click(screen.getByTestId("sla-failed-level-2-user-dev-operator"));
  fireEvent.change(screen.getByTestId("sla-failed-level-2-minutes"), { target: { value: "0" } });
  expect(screen.getByTestId("sla-errors").textContent).toContain("Failed level 2: more minutes than level 1");
  fireEvent.change(screen.getByTestId("sla-failed-level-2-minutes"), { target: { value: "5" } });
  fireEvent.click(screen.getByTestId("sla-running_long-add"));
  fireEvent.click(screen.getByTestId("sla-running_long-level-1-user-dev-operator"));
  expect(screen.getByTestId("sla-errors").textContent).toContain("Running long: after how many minutes");
  fireEvent.change(screen.getByTestId("sla-running-long-minutes"), { target: { value: "45" } });
  await waitFor(() => expect(screen.queryByTestId("sla-errors")).toBeNull());
  expect((screen.getByTestId("sla-save") as HTMLButtonElement).disabled).toBe(false);
  // a fifth level cannot be added
  for (let n = 3; n <= 4; n += 1) fireEvent.click(screen.getByTestId("sla-failed-add"));
  expect((screen.getByTestId("sla-failed-add") as HTMLButtonElement).disabled).toBe(true);
});

// Phase 7.31b, T2: the provider's side, contacts on a level, and a send to a contact outside the app shown as not sent.
const PAT = { id: "r1", contact_id: "00000000-0000-4000-8000-0000000000c7", version: 1, created_at: "2026-12-07T08:00:00Z",
              decided_by: "dev-operator", name: "Pat Provider", email: "pat@vendor.example", organisation: "Synthetic Vendor",
              side: "sender" as const, user_id: null };

test("a provider-side level names a contact; the post carries the sender side", async () => {
  const saved = { outcome: "sla_saved", sla: { ...CONFIG, version: 2 } };
  const stub = show({ ...NOT_SET, contacts: [PAT] }, EDEN, "recurring", { [`POST ${URL}`]: saved });
  fireEvent.click(await screen.findByTestId("sla-change"));
  fireEvent.click(screen.getByTestId("sla-failed-add"));
  fireEvent.click(screen.getByTestId("sla-failed-level-1-user-dev-exceptions"));
  fireEvent.click(screen.getByTestId("sla-sender-failed-add"));
  expect(screen.getByTestId("sla-errors").textContent).toContain("Failed (provider side) level 1: choose at least one person or contact");
  fireEvent.click(screen.getByTestId("sla-sender-failed-level-1-contact-Pat Provider"));
  await waitFor(() => expect((screen.getByTestId("sla-save") as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(screen.getByTestId("sla-save"));
  await screen.findByTestId("sla-note");
  const post = stub.mock.calls.find(([u, init]) => String(u) === URL && init?.method === "POST")!;
  expect(JSON.parse(post[1]?.body as string)).toEqual({
    late: [], running_long: [], running_long_minutes: null,
    failed: [{ level: 1, minutes: 0, recipients: ["dev-exceptions"] }],
    sender: { late: [], running_long: [], failed: [{ level: 1, minutes: 0, recipients: [], contacts: [PAT.contact_id] }] },
  });
});

test("the ladder in force names the provider side, and a send to a contact outside the app says it was not sent", async () => {
  const config = { ...CONFIG, sender: { late: [], running_long: [],
                                        failed: [{ level: 1, minutes: 0, recipients: [], contacts: [PAT.contact_id] }] } };
  const breach = { ...BREACH, sends: [...BREACH.sends, { level: 1, side: "sender", recipients: [], sent_at: "2026-12-04T10:00:30Z",
    contacts: [{ contact_id: PAT.contact_id, name: "Pat Provider", channel: "external_pending", email: "pat@vendor.example",
                 user_id: null }] }] };
  show({ ...SHOWN, current: config, versions: [config], breaches: [breach], contacts: [PAT] });
  expect((await screen.findByTestId("sla-current-sender-failed")).textContent).toBe(
    "Failed, provider side: level 1 Pat Provider at 0 min");
  const sends = screen.getAllByTestId("sla-send").map((s) => s.textContent ?? "");
  expect(sends.filter((s) => s.startsWith("Provider side level 1 to Pat Provider (external, not sent: pat@vendor.example), ")))
    .toHaveLength(1);
  expect(sends.filter((s) => s.startsWith("Level 1 to Eden Exceptions, "))).toHaveLength(1);
});
