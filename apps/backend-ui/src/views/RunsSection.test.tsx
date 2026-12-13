// Phase 7.40, T2: the feed page's Runs section, over its last 30 scheduled loads: average, 90th percentile, slowest and
// latest per measure, and a one-series chart of load duration; fewer than 2 loads says so. Synthetic data only.
import { cleanup, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { RunsShownT } from "../api";
import { renderWithTheme, stubFetch } from "../test/fixtures";
import RunsSection from "./RunsSection";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const point = (id: string, minutes: number, day = 1) => ({ load_id: id, received_at: `2026-12-0${day}T06:40:00Z`, minutes });
const FEWER = "Fewer than 2 loads: no figure yet.";

function runs(overrides: Partial<RunsShownT> = {}): RunsShownT {
  return {
    outcome: "runs_shown", feed_id: "feed-1", last: 30, runs: [],
    measures: [
      { measure: "arrival_delay", label: "Arrival delay (received − expected)", count: 3, average: 4.3, p90: 10.0,
        slowest: point("l3", 10.0, 3), latest: point("l3", 10.0, 3), note: null },
      { measure: "load_duration", label: "Load duration (started → certified)", count: 3, average: 12.0, p90: 20.0,
        slowest: point("l2", 20.0, 2), latest: point("l3", 8.0, 3), note: null },
      { measure: "end_to_end", label: "End to end (expected → certified)", count: 1, average: null, p90: null, slowest: null,
        latest: null, note: FEWER },
    ],
    chart: [point("l1", 8.0, 1), point("l2", 20.0, 2), point("l3", 8.0, 3)],
    ...overrides,
  };
}

const show = () => renderWithTheme(<RunsSection feedId="feed-1" devUser="dev-operator" />);

test("each measure shows its average, 90th percentile, slowest and latest; one with fewer than 2 loads says so", async () => {
  stubFetch({ "GET /api/amaze/feeds/feed-1/runs": runs() });
  show();
  const delay = await screen.findByTestId("runs-measure-arrival_delay");
  expect(delay.textContent).toContain("Arrival delay");
  expect(screen.getByTestId("runs-average-arrival_delay").textContent).toBe("4.3 min");
  expect(screen.getByTestId("runs-p90-load_duration").textContent).toBe("20.0 min");
  expect(screen.getByTestId("runs-slowest-load_duration").textContent).toContain("20.0 min");
  expect(screen.getByTestId("runs-latest-load_duration").textContent).toContain("8.0 min");
  expect(screen.getByTestId("runs-measure-end_to_end").textContent).toContain(FEWER);
  expect(screen.queryByTestId("runs-average-end_to_end")).toBeNull();
  expect(screen.getByTestId("runs-count").textContent).toContain("last 30 scheduled loads");
});

test("the chart is one series of load duration, oldest first, in the theme's tokens", async () => {
  stubFetch({ "GET /api/amaze/feeds/feed-1/runs": runs() });
  show();
  const chart = await screen.findByTestId("runs-chart");
  const lines = chart.querySelectorAll("polyline");
  expect(lines).toHaveLength(1);
  expect(lines[0].getAttribute("stroke")).toMatch(/^var\(--amz-/);
  expect(lines[0].getAttribute("points")?.trim().split(" ")).toHaveLength(3);
  expect(chart.querySelectorAll("circle")).toHaveLength(3);
  expect(chart.querySelector("circle title")?.textContent).toContain("8.0 min");
});

test("fewer than 2 loads: every measure says so and there is no chart", async () => {
  const fewer = (measure: "arrival_delay" | "load_duration" | "end_to_end") => ({
    measure, label: measure, count: 1, average: null, p90: null, slowest: null, latest: null, note: FEWER });
  stubFetch({ "GET /api/amaze/feeds/feed-1/runs": runs({
    measures: [fewer("arrival_delay"), fewer("load_duration"), fewer("end_to_end")], chart: [] }) });
  show();
  await screen.findByTestId("runs-measure-arrival_delay");
  expect(screen.getAllByText(FEWER)).toHaveLength(3);
  expect(screen.queryByTestId("runs-chart")).toBeNull();
});
