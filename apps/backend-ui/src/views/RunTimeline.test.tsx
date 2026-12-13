// Phase 7.40, T1: a load's run timeline opens from the Loads list, oldest first, each event with its time; an old load says
// what was not recorded then. Synthetic data only.
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { RunTimelineT } from "../api";
import { feedPage, renderWithTheme, scheduledLoad, stubFetch } from "../test/fixtures";
import LoadsSection from "./LoadsSection";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function timeline(overrides: Partial<RunTimelineT> = {}): RunTimelineT {
  return {
    outcome: "timeline_shown", load_id: "load-1", feed_id: "feed-1", feed_code: "syn_feed", purpose: "scheduled",
    status: "held", not_recorded: [], note: null,
    events: [
      { event: "file_arrived", at: "2026-12-01T06:31:00Z", words: "File arrived.", detail: {} },
      { event: "arrival_checked", at: "2026-12-01T06:31:02Z", words: "Arrival checked: on time complete.", detail: {} },
      { event: "certified", at: "2026-12-01T06:33:00Z", words: "Certified: held, trust 50.0 (threshold 90.0).", detail: {} },
      { event: "breach_opened", at: "2026-12-01T06:35:00Z", words: "SLA breach opened: Exceptions over tolerance.", detail: {} },
      { event: "level_sent", at: "2026-12-01T06:35:00Z", words: "Exceptions over tolerance, level 1 sent to Night desk.",
        detail: {} },
    ],
    ...overrides,
  };
}

const show = () => renderWithTheme(
  <LoadsSection page={feedPage({ loads: [scheduledLoad({ status: "held" })] })} devUser="dev-operator" roles={["operations"]}
                onChange={vi.fn()} onMessage={vi.fn()} onError={vi.fn()} />);

test("a load's Timeline button opens its events in order, each with its time", async () => {
  const fetch = stubFetch({ "GET /api/amaze/loads/load-1/timeline": timeline() });
  show();
  expect(screen.queryByTestId("run-timeline")).toBeNull();  // nothing is fetched before it is opened
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Timeline" }));
  await waitFor(() => expect(screen.getAllByTestId("run-event")).toHaveLength(5));
  const events = screen.getAllByTestId("run-event");
  expect(events.map((e) => e.getAttribute("data-event"))).toEqual(
    ["file_arrived", "arrival_checked", "certified", "breach_opened", "level_sent"]);
  expect(events[2].textContent).toContain("Certified: held, trust 50.0");
  for (const e of events) expect(e.querySelector("[data-testid='run-event-at']")?.textContent).toMatch(/2026/);
  expect(screen.queryByTestId("run-timeline-note")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Hide timeline" }));
  expect(screen.queryByTestId("run-timeline")).toBeNull();
});

test("a load from before 7.40 says what was not recorded then", async () => {
  stubFetch({ "GET /api/amaze/loads/load-1/timeline": timeline({
    not_recorded: ["arrival checked", "dependent feeds told"],
    note: "Not recorded before phase 7.40: arrival checked, dependent feeds told." }) });
  show();
  fireEvent.click(screen.getByRole("button", { name: "Timeline" }));
  expect((await screen.findByTestId("run-timeline-note")).textContent)
    .toBe("Not recorded before phase 7.40: arrival checked, dependent feeds told.");
});

test("a timeline that cannot be read says so", async () => {
  stubFetch({});
  show();
  fireEvent.click(screen.getByRole("button", { name: "Timeline" }));
  expect((await screen.findByTestId("run-timeline-error")).textContent).toContain("404");
});
