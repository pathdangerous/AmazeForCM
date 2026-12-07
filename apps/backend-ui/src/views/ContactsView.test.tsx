import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { User } from "../api";
import { renderWithTheme, stubFetch, USERS } from "../test/fixtures";
import ContactsView, { contactErrors } from "./ContactsView";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Phase 7.31b, T1: Govern -> Contacts. Every backend role reads; the backend team adds and edits (a new version).
const OLIVE: User = { id: "dev-operator", display_name: "Olive Operator", email: "o@example.test", app: "backend",
                      roles: ["backend_team", "data_owner"] };
const STEWARD = USERS.find((u) => u.roles.includes("data_steward"))!;
const PAT = { id: "r1", contact_id: "00000000-0000-4000-8000-0000000000c7", version: 1, created_at: "2026-12-07T08:00:00Z",
              decided_by: "dev-operator", name: "Pat Provider", email: "pat@vendor.example", organisation: "Synthetic Vendor",
              side: "sender", user_id: null };
const LISTED = { outcome: "contacts_listed", contacts: [PAT], users: ["dev-operator", "dev-requester"] };
const PEOPLE = { "dev-operator": "Olive Operator", "dev-requester": "Riley Requester" };

test("the list says who each contact is and that one without an app user is recorded, not sent", async () => {
  stubFetch({ "GET /api/amaze/contacts": LISTED });
  renderWithTheme(<ContactsView devUser={STEWARD.id} me={STEWARD} people={PEOPLE} />);
  const row = await screen.findByTestId("contact-row-Pat Provider");
  expect(row.textContent).toContain("pat@vendor.example");
  expect(row.textContent).toContain("Sender (the provider)");
  expect(row.textContent).toContain("none (recorded, not sent)");
  expect(screen.queryByTestId("contact-add")).toBeNull(); // a steward reads only
});

test("the backend team adds a contact with native selects; a bad email keeps Save off", async () => {
  const saved = { outcome: "contact_saved", contact: { ...PAT, name: "Desk", contact_id: "c2", user_id: "dev-requester" } };
  const stub = stubFetch({ "GET /api/amaze/contacts": LISTED, "POST /api/amaze/contacts": saved });
  renderWithTheme(<ContactsView devUser={OLIVE.id} me={OLIVE} people={PEOPLE} />);
  fireEvent.click(await screen.findByTestId("contact-add"));
  fireEvent.change(screen.getByTestId("contact-name"), { target: { value: "Desk" } });
  fireEvent.change(screen.getByTestId("contact-email"), { target: { value: "desk@vendor" } });
  fireEvent.change(screen.getByTestId("contact-organisation"), { target: { value: "Synthetic Vendor" } });
  expect((screen.getByTestId("contact-save") as HTMLButtonElement).disabled).toBe(true);
  fireEvent.change(screen.getByTestId("contact-email"), { target: { value: "desk@vendor.example" } });
  const user = screen.getByTestId("contact-user") as HTMLSelectElement;
  expect(user.tagName).toBe("SELECT");
  fireEvent.change(user, { target: { value: "dev-requester" } });
  fireEvent.click(screen.getByTestId("contact-save"));
  expect((await screen.findByTestId("contacts-note")).textContent).toBe("Desk: saved as version 1.");
  const post = stub.mock.calls.find(([u, init]) => String(u) === "/api/amaze/contacts" && init?.method === "POST")!;
  expect(JSON.parse(post[1]?.body as string)).toEqual({ name: "Desk", email: "desk@vendor.example",
    organisation: "Synthetic Vendor", side: "sender", user_id: "dev-requester" });
});

test("Edit posts the next version of the same contact", async () => {
  const saved = { outcome: "contact_saved", contact: { ...PAT, version: 2, email: "pat.p@vendor.example" } };
  const stub = stubFetch({ "GET /api/amaze/contacts": LISTED, [`POST /api/amaze/contacts/${PAT.contact_id}`]: saved });
  renderWithTheme(<ContactsView devUser={OLIVE.id} me={OLIVE} people={PEOPLE} />);
  fireEvent.click(await screen.findByRole("button", { name: "Edit Pat Provider" }));
  fireEvent.change(screen.getByTestId("contact-email"), { target: { value: "pat.p@vendor.example" } });
  fireEvent.click(screen.getByTestId("contact-save"));
  await waitFor(() => expect(stub.mock.calls.some(([u, init]) => String(u).endsWith(PAT.contact_id) && init?.method === "POST")).toBe(true));
  expect((await screen.findByTestId("contacts-note")).textContent).toBe("Pat Provider: saved as version 2.");
});

test("the form's own check names what is missing", () => {
  expect(contactErrors({ name: "", email: "x", organisation: "", side: "sender", user_id: null })).toEqual([
    "A name", "An email address (name@domain.example)", "An organisation"]);
});
