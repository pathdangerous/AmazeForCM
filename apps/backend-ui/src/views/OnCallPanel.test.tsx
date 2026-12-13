// Phase 7.40, T3: the on-call panel in a Monitoring row: the event, its impact at the current level, the team to call now
// (on-call number, group email), the next step, and when the next level goes and to whom. Nothing open: no panel.
import { cleanup, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { OnCallItemT } from "../api";
import { renderWithTheme } from "../test/fixtures";
import OnCallPanel from "./OnCallPanel";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function item(overrides: Partial<OnCallItemT> = {}): OnCallItemT {
  return {
    event: "exceptions_over_tolerance", event_name: "Exceptions over tolerance", since: "2026-12-01T06:35:00Z",
    breach_id: "b1", load_id: "l1", level: 1, side: "receiver", impact: "The desk prices from yesterday's file.",
    teams: [{ name: "On-call desk", on_call: "+44 7700 900130", group_email: "desk@amaze.example" }], no_team: null,
    next_step: "Open the Exception manager; ask the provider for a fresh file if the errors are theirs",
    next_level: { level: 2, side: "receiver", at: "2026-12-01T07:05:00Z", teams: ["On-call head"] }, no_next: null,
    ...overrides,
  };
}

test("each part of the line: event, impact, the team to call now, the next step and the next level", () => {
  renderWithTheme(<OnCallPanel items={[item()]} />);
  const panel = screen.getByTestId("on-call");
  const one = within(panel).getByTestId("on-call-item");
  expect(one.getAttribute("data-event")).toBe("exceptions_over_tolerance");
  expect(within(one).getByTestId("on-call-event").textContent).toContain("Exceptions over tolerance, level 1");
  expect(within(one).getByTestId("on-call-impact").textContent).toBe("Impact: The desk prices from yesterday's file.");
  expect(within(one).getByTestId("on-call-team").textContent)
    .toBe("Call now: On-call desk, on call +44 7700 900130, desk@amaze.example");
  expect(within(one).getByTestId("on-call-next-step").textContent)
    .toBe("Next step: Open the Exception manager; ask the provider for a fresh file if the errors are theirs");
  const next = within(one).getByTestId("on-call-next-level").textContent ?? "";
  expect(next).toMatch(/^Next: level 2 at .*2026.* to On-call head\.$/);
});

test("no level sent yet, no further level, and a team without a number or an email say so", () => {
  renderWithTheme(<OnCallPanel items={[
    item({ level: null, side: null, impact: null, teams: [], no_team: "No team is on the ladder yet.",
           next_level: { level: 1, side: "receiver", at: null, teams: ["On-call desk"] } }),
    item({ level: 2, impact: null, teams: [{ name: "On-call head", on_call: null, group_email: null }], next_level: null,
           no_next: "No further level." }),
  ]} />);
  const [first, second] = screen.getAllByTestId("on-call-item");
  expect(within(first).getByTestId("on-call-team").textContent).toBe("No team is on the ladder yet.");
  expect(within(first).queryByTestId("on-call-impact")).toBeNull();
  expect(within(first).getByTestId("on-call-next-level").textContent)
    .toBe("Next: level 1 to On-call desk, when the SLA check opens the breach.");
  expect(within(second).getByTestId("on-call-impact").textContent).toBe("Impact: not stated");
  expect(within(second).getByTestId("on-call-team").textContent).toBe("Call now: On-call head, on call not set, no group email");
  expect(within(second).getByTestId("on-call-next-level").textContent).toBe("No further level.");
});

test("a row with nothing open has no panel", () => {
  renderWithTheme(<OnCallPanel items={[]} />);
  expect(screen.queryByTestId("on-call")).toBeNull();
});
