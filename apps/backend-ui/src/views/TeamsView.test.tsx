import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { User } from "../api";
import { renderWithTheme, stubFetch, USERS } from "../test/fixtures";
import TeamsView, { teamErrors } from "./TeamsView";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Phase 7.39, T1: Govern -> Teams. Every backend role reads; the backend team adds and edits (a new version). Members are
// app users and/or contacts. Phase 7.40, T5: picked in one searchable Mantine MultiSelect, "Members", grouped App users and
// Contacts (the exception to "selects stay native" is the SLA table, the dependency picker and the Teams page).
const OLIVE: User = { id: "dev-operator", display_name: "Olive Operator", email: "o@example.test", app: "backend",
                      roles: ["backend_team", "data_owner"] };
const STEWARD = USERS.find((u) => u.roles.includes("data_steward"))!;
const SAM = { id: "r1", contact_id: "00000000-0000-4000-8000-0000000000c8", version: 1, created_at: "2026-12-08T08:00:00Z",
              decided_by: "seed", name: "Sam Support", email: "support@vendor.example", organisation: "Synthetic Vendor",
              side: "sender", user_id: null };
const L1 = { id: "t1", team_id: "00000000-0000-4000-8000-0000000000e1", version: 1, created_at: "2026-12-08T08:00:00Z",
             decided_by: "seed", name: "IT Operations L1", side: "receiver", group_email: "it-ops-l1@amaze.example",
             on_call: "+44 7700 900101", users: ["dev-exceptions"], contacts: [] };
const SUPPORT = { ...L1, id: "t2", team_id: "00000000-0000-4000-8000-0000000000e2", name: "Provider Support", side: "sender",
                  group_email: "support@vendor.example", on_call: null, users: [], contacts: [SAM.contact_id] };
const LISTED = { outcome: "teams_listed", teams: [L1, SUPPORT], users: ["dev-exceptions", "dev-operator"], contacts: [SAM] };
const PEOPLE = { "dev-exceptions": "Eden Exceptions", "dev-operator": "Olive Operator" };

// Phase 7.40, T5: one option of the Members picker, found by its label (opening the dropdown first).
function pick(label: string) {
  fireEvent.click(screen.getByRole("combobox", { name: "Members" }));
  fireEvent.click(screen.getByRole("option", { name: label }));
}

test("the list shows each team's side, group email, on-call number and members", async () => {
  stubFetch({ "GET /api/amaze/teams": LISTED });
  renderWithTheme(<TeamsView devUser={STEWARD.id} me={STEWARD} people={PEOPLE} />);
  const l1 = await screen.findByTestId("team-row-IT Operations L1");
  expect(l1.textContent).toContain("Our side");
  expect(l1.textContent).toContain("it-ops-l1@amaze.example");
  expect(l1.textContent).toContain("+44 7700 900101");
  expect(l1.textContent).toContain("Eden Exceptions");
  const support = screen.getByTestId("team-row-Provider Support");
  expect(support.textContent).toContain("Provider side");
  expect(support.textContent).toContain("Sam Support (contact)");
  expect(support.textContent).toContain("not set");
  expect(screen.queryByTestId("team-add")).toBeNull(); // a steward reads only
});

test("an empty list says what to do", async () => {
  stubFetch({ "GET /api/amaze/teams": { ...LISTED, teams: [] } });
  renderWithTheme(<TeamsView devUser={OLIVE.id} me={OLIVE} people={PEOPLE} />);
  expect((await screen.findByTestId("teams-empty")).textContent).toContain("Add team");
});

test("the backend team adds a team; no member or a bad email keeps Save off", async () => {
  const saved = { outcome: "team_saved", team: { ...L1, name: "Desk", team_id: "e3" } };
  const stub = stubFetch({ "GET /api/amaze/teams": LISTED, "POST /api/amaze/teams": saved });
  renderWithTheme(<TeamsView devUser={OLIVE.id} me={OLIVE} people={PEOPLE} />, { env: "test" }); // 7.40: MultiSelect
  fireEvent.click(await screen.findByTestId("team-add"));
  fireEvent.change(screen.getByTestId("team-name"), { target: { value: "Desk" } });
  fireEvent.change(screen.getByTestId("team-email"), { target: { value: "desk@amaze" } });
  expect((screen.getByTestId("team-save") as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByTestId("team-errors").textContent).toContain("At least one member");
  fireEvent.change(screen.getByTestId("team-email"), { target: { value: "desk@amaze.example" } });
  fireEvent.change(screen.getByTestId("team-on-call"), { target: { value: "+44 7700 900111" } });
  expect((screen.getByTestId("team-side") as HTMLSelectElement).tagName).toBe("SELECT");
  pick("Olive Operator"); // 7.40: was the team-user-dev-operator checkbox
  pick("Sam Support (Synthetic Vendor)"); // 7.40: was the team-contact-Sam Support checkbox
  fireEvent.click(screen.getByTestId("team-save"));
  expect((await screen.findByTestId("teams-note")).textContent).toBe("Desk: saved as version 1.");
  const post = stub.mock.calls.find(([u, init]) => String(u) === "/api/amaze/teams" && init?.method === "POST")!;
  expect(JSON.parse(post[1]?.body as string)).toEqual({ name: "Desk", side: "receiver", group_email: "desk@amaze.example",
    on_call: "+44 7700 900111", users: ["dev-operator"], contacts: [SAM.contact_id] });
});

test("Edit posts the next version of the same team", async () => {
  const saved = { outcome: "team_saved", team: { ...L1, version: 2, on_call: "+44 7700 900199" } };
  const stub = stubFetch({ "GET /api/amaze/teams": LISTED, [`POST /api/amaze/teams/${L1.team_id}`]: saved });
  renderWithTheme(<TeamsView devUser={OLIVE.id} me={OLIVE} people={PEOPLE} />);
  fireEvent.click(await screen.findByRole("button", { name: "Edit IT Operations L1" }));
  fireEvent.change(screen.getByTestId("team-on-call"), { target: { value: "+44 7700 900199" } });
  fireEvent.click(screen.getByTestId("team-save"));
  await waitFor(() => expect(stub.mock.calls.some(([u, init]) => String(u).endsWith(L1.team_id) && init?.method === "POST")).toBe(true));
  expect((await screen.findByTestId("teams-note")).textContent).toBe("IT Operations L1: saved as version 2.");
});

test("the form's own check names what is missing", () => {
  expect(teamErrors({ name: "", side: "receiver", group_email: "x", on_call: null, users: [], contacts: [] })).toEqual([
    "A name", "A group email address (name@domain.example) or none", "At least one member (a user or a contact)"]);
});

test("Members is one searchable picker grouped App users and Contacts; a member is picked and removed", async () => {
  const stub = stubFetch({ "GET /api/amaze/teams": LISTED, "POST /api/amaze/teams": { outcome: "team_saved", team: L1 } });
  renderWithTheme(<TeamsView devUser={OLIVE.id} me={OLIVE} people={PEOPLE} />, { env: "test" });
  fireEvent.click(await screen.findByTestId("team-add"));
  expect(screen.queryAllByRole("checkbox")).toHaveLength(0);
  const members = screen.getByRole("combobox", { name: "Members" });
  fireEvent.click(members);
  expect(screen.getByText("App users")).toBeTruthy();
  expect(screen.getByText("Contacts")).toBeTruthy();
  fireEvent.change(members, { target: { value: "sam" } });
  expect(screen.queryByRole("option", { name: "Olive Operator" })).toBeNull();
  fireEvent.click(screen.getByRole("option", { name: "Sam Support (Synthetic Vendor)" }));
  fireEvent.change(members, { target: { value: "" } });
  pick("Eden Exceptions");
  pick("Olive Operator");
  pick("Eden Exceptions"); // picked again: removed
  fireEvent.change(screen.getByTestId("team-name"), { target: { value: "Desk" } });
  fireEvent.click(screen.getByTestId("team-save"));
  await waitFor(() => expect(stub.mock.calls.some(([, init]) => init?.method === "POST")).toBe(true));
  const post = stub.mock.calls.find(([, init]) => init?.method === "POST")!;
  const body = JSON.parse(post[1]?.body as string);
  expect([body.users, body.contacts]).toEqual([["dev-operator"], [SAM.contact_id]]);
});

test("Edit shows the team's members already picked; removing the last one keeps Save off", async () => {
  stubFetch({ "GET /api/amaze/teams": LISTED });
  renderWithTheme(<TeamsView devUser={OLIVE.id} me={OLIVE} people={PEOPLE} />, { env: "test" });
  fireEvent.click(await screen.findByRole("button", { name: "Edit IT Operations L1" }));
  const form = screen.getByTestId("team-form");
  expect(form.textContent).toContain("Eden Exceptions");
  pick("Eden Exceptions");
  expect((screen.getByTestId("team-save") as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByTestId("team-errors").textContent).toContain("At least one member");
});
