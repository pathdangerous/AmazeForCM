import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { FeedRow } from "../api";
import { PEOPLE, renderWithTheme, stubFetch } from "../test/fixtures";
import FeedRegistryView from "./FeedRegistryView";

const NAMES = Object.fromEntries(PEOPLE.map((p) => [p.id, p.display_name]));

const FEED: FeedRow = {
  id: "00000000-0000-4000-8000-000000000001", created_at: "2026-11-18T09:00:00Z", code: "syn_test_feed",
  name: "Test feed", stage: "registered", requirement_id: null, owner_id: "dev-data-owner",
  source_ref: "files/test_feed.csv", registered_at: null, source_name: "Synthetic test source",
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test("the registry renders a stubbed feed list with its feed-link", async () => {
  stubFetch({ "GET /api/amaze/feeds": [FEED] });
  renderWithTheme(<FeedRegistryView devUser="dev-backend-team" people={NAMES} />);
  const link = await screen.findByTestId("feed-link-syn_test_feed");
  expect(link.tagName).toBe("A"); // the story clicks it (plan, 10.3)
  expect(link.getAttribute("href")).toBe(`#/feed/${FEED.id}`);
  expect(screen.getByTestId("feeds-table").tagName).toBe("TABLE");
  expect(screen.getByRole("group", { name: "Stage" })).toBeTruthy();
});

const OPS = { id: "dev-operations", display_name: "Opal Operations", email: "o@example.test", roles: ["operations"], app: "backend" as const };

test("phase 7.9: the stage filter has Paused, and a paused feed is listed as paused", async () => {
  stubFetch({ "GET /api/amaze/feeds": [{ ...FEED, stage: "paused" }] });
  renderWithTheme(<FeedRegistryView devUser="dev-backend-team" people={NAMES} />);
  const row = (await screen.findByTestId("feeds-table")).querySelector("tbody tr") as HTMLElement;
  expect(row.textContent).toContain("paused");
  expect(screen.getByRole("button", { name: "Paused" })).toBeTruthy();
});

test("phase 7.9: operations gets Pause and Delete per row, and the list is read again after a pause", async () => {
  const fetchStub = stubFetch({ "GET /api/amaze/feeds": [FEED], [`POST /api/amaze/feeds/${FEED.id}/pause`]: { result: {} },
                                "POST /api/amaze/impact": { outcome: "no_impact", reason: "Nothing a consumer has is touched." } });
  renderWithTheme(<FeedRegistryView devUser="dev-operations" people={NAMES} me={OPS} />);
  const row = (await screen.findByTestId("feeds-table")).querySelector("tbody tr") as HTMLElement;
  expect(within(row).getByRole("button", { name: "Pause" })).toBeTruthy();
  expect(within(row).getByRole("button", { name: "Delete" })).toBeTruthy();
  fireEvent.click(within(row).getByRole("button", { name: "Pause" }));
  fireEvent.change(screen.getByLabelText("Why it is paused"), { target: { value: "The vendor changes its layout" } });
  await waitFor(() => expect((screen.getByRole("button", { name: "Pause feed" }) as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(screen.getByRole("button", { name: "Pause feed" }));
  await waitFor(() => expect(fetchStub.mock.calls.filter(([u, i]) => String(u) === "/api/amaze/feeds" && !i?.method).length).toBe(2));
});

test("phase 7.9: a user who is neither owner nor operations sees no controls in the registry", async () => {
  stubFetch({ "GET /api/amaze/feeds": [FEED] });
  renderWithTheme(<FeedRegistryView devUser="dev-backend-team" people={NAMES}
                                    me={{ ...OPS, id: "dev-backend-team", roles: ["backend_team"] }} />);
  await screen.findByTestId("feeds-table");
  expect(screen.queryByRole("button", { name: "Pause" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Delete" })).toBeNull();
});

test("P3 and P4: the owner by name, the source by its catalogue name with the reference beside it", async () => {
  stubFetch({ "GET /api/amaze/feeds": [FEED, { ...FEED, id: "00000000-0000-4000-8000-000000000002", code: "syn_other",
                                               owner_id: null, source_name: null }] });
  renderWithTheme(<FeedRegistryView devUser="dev-backend-team" people={NAMES} />);
  const table = await screen.findByTestId("feeds-table");
  const [first, second] = Array.from(table.querySelectorAll("tbody tr"));
  expect(first.textContent).toContain("Devon Owner");
  expect(first.textContent).not.toContain("dev-data-owner");
  expect(first.querySelector('[data-testid="source-name"]')?.textContent).toBe("Synthetic test source");
  expect(first.querySelector('[data-testid="source-ref"]')?.textContent).toBe("files/test_feed.csv");
  expect(second.querySelector('[data-testid="source-name"]')).toBeNull(); // no catalogue name: the reference only
  expect(second.textContent).toContain("files/test_feed.csv");
});

test("P5: the empty registry says when feeds appear, with no project word", async () => {
  stubFetch({ "GET /api/amaze/feeds": [] });
  renderWithTheme(<FeedRegistryView devUser="dev-backend-team" people={NAMES} />);
  const empty = await screen.findByTestId("feeds-empty");
  expect(empty.textContent).toContain("No feeds yet.");
  expect(empty.textContent).toContain("Feeds appear here when a requester's source is selected.");
  expect(empty.textContent).not.toContain("phase");
});
