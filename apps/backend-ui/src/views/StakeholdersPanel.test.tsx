import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { User } from "../api";
import { FEED_ID, renderWithTheme, stubFetch, USERS } from "../test/fixtures";
import StakeholdersPanel from "./StakeholdersPanel";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Phase 7.31b, T3 and T4: who hears when the feed is onboarded, and the summaries that went out.
const URL = `/api/amaze/feeds/${FEED_ID}/stakeholders`;
const OLIVE: User = { id: "dev-operator", display_name: "Olive Operator", email: "o@example.test", app: "backend",
                      roles: ["backend_team"] };
const STEWARD = USERS.find((u) => u.roles.includes("data_steward"))!;
const PEOPLE = { "dev-operator": "Olive Operator", "dev-requester": "Riley Requester" };
const PAT = { id: "r1", contact_id: "00000000-0000-4000-8000-0000000000c7", version: 1, created_at: "2026-12-07T08:00:00Z",
              decided_by: "dev-operator", name: "Pat Provider", email: "pat@vendor.example", organisation: "Synthetic Vendor",
              side: "sender", user_id: null };
const CURRENT = { id: "k1", feed_id: FEED_ID, version: 1, users: ["dev-requester"], contacts: [PAT.contact_id],
                  decided_by: "dev-operator", created_at: "2026-12-07T09:00:00Z" };
const SHOWN = { outcome: "stakeholders_shown", feed_id: FEED_ID, current: CURRENT, versions: [CURRENT], contacts: [PAT],
  users: ["dev-operator", "dev-requester"], sent: [
    { go_live_id: "g1", channel: "external_pending", user_id: null, contact_id: PAT.contact_id, email: "pat@vendor.example",
      sent_at: "2026-12-07T10:00:00Z" },
    { go_live_id: "g1", channel: "inapp", user_id: "dev-requester", contact_id: null, email: null, sent_at: "2026-12-07T10:00:00Z" },
  ] };
const NOT_SET = { outcome: "stakeholders_not_set", feed_id: FEED_ID, contacts: [PAT], users: ["dev-operator", "dev-requester"] };

test("the stakeholders in force and each summary sent, an external one shown as not sent", async () => {
  stubFetch({ [`GET ${URL}`]: SHOWN });
  renderWithTheme(<StakeholdersPanel feedId={FEED_ID} me={STEWARD} devUser={STEWARD.id} people={PEOPLE} />);
  expect((await screen.findByTestId("stakeholders-current")).textContent).toBe("Told at each go-live: Riley Requester, Pat Provider");
  const sent = screen.getByTestId("stakeholders-sent").textContent ?? "";
  expect(sent).toContain("Onboarding summary to Pat Provider, external, not sent (pat@vendor.example)");
  expect(sent).toContain("Onboarding summary to Riley Requester, in the app");
  expect(screen.queryByTestId("stakeholders-change")).toBeNull(); // only the backend team sets them
});

test("the backend team ticks users and contacts and saves a version", async () => {
  const onSaved = vi.fn();
  const saved = { outcome: "stakeholders_saved", stakeholders: { ...CURRENT, contacts: [] } };
  const stub = stubFetch({ [`GET ${URL}`]: NOT_SET, [`POST ${URL}`]: saved });
  renderWithTheme(<StakeholdersPanel feedId={FEED_ID} me={OLIVE} devUser={OLIVE.id} people={PEOPLE} onSaved={onSaved} />);
  expect((await screen.findByTestId("stakeholders-current")).textContent).toContain("No stakeholders set");
  fireEvent.click(screen.getByTestId("stakeholders-change"));
  fireEvent.click(screen.getByTestId("stakeholder-user-dev-requester"));
  fireEvent.click(screen.getByTestId("stakeholder-contact-Pat Provider"));
  fireEvent.click(screen.getByTestId("stakeholders-save"));
  expect((await screen.findByTestId("stakeholders-note")).textContent).toBe("Saved as version 1.");
  const post = stub.mock.calls.find(([u, init]) => String(u) === URL && init?.method === "POST")!;
  expect(JSON.parse(post[1]?.body as string)).toEqual({ users: ["dev-requester"], contacts: [PAT.contact_id] });
  await waitFor(() => expect(onSaved).toHaveBeenCalled());
});
