import { cleanup, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { feedPage, renderWithTheme, scheduledLoad } from "../test/fixtures";
import LoadsSection from "./LoadsSection";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const show = (load = scheduledLoad()) => renderWithTheme(
  <LoadsSection page={feedPage({ loads: [load] })} devUser="dev-operator" roles={["operations"]} onChange={vi.fn()}
                onMessage={vi.fn()} onError={vi.fn()} />);

test("the certification shows waived rows apart from flagged ones (7.14)", () => {
  show(scheduledLoad({ certification: { rows: 10, flagged_rows: 1, waived_rows: 2, waived_counts: { r: 2 },
    trust_score: "90.0", threshold: "90.0", outcome: "released", warned: [] } }));
  const text = screen.getByTestId("certification").textContent ?? "";
  expect(text).toContain("1 of 10 rows flagged");
  expect(text).toContain("2 more waived (counted as unflagged)");
});

test("a load held by a rule error says so in red and names each rule and its error (7.33b)", () => {
  show(scheduledLoad({ status: "held", rule_errors: [{ rule_key: "broken", error: "Binder Error: no_such_column", load_id: "l",
    at: "2026-12-06T10:00:00Z" }], certification: { rows: 4, flagged_rows: 0, trust_score: "100.0", threshold: "90.0",
    outcome: "held_consumers_warned", warned: [] } }));
  const shown = screen.getByTestId("certification");
  expect(shown.className).toBe("bad");
  expect(shown.textContent).toContain("Held: rule error");
  expect(screen.getByTestId("rule-errors").textContent).toContain("broken: Binder Error: no_such_column");
});

test("a load whose file a pattern took shows its as-of date; one without says nothing (7.35)", () => {
  const { unmount } = show(scheduledLoad({ as_of_date: "2026-12-02" }));
  expect(screen.getByTestId("as-of-date").textContent).toBe("As of 2026-12-02");
  unmount();
  show();
  expect(screen.queryByTestId("as-of-date")).toBeNull();
});

test("a load without waived rows says nothing about waivers", () => {
  show();
  expect(screen.getByTestId("certification").textContent).not.toContain("waived");
});

test("a held scheduled load and a failed one can be raised as a defect; a released one and a test load cannot", () => {
  const { unmount } = show(scheduledLoad({ id: "held-1", status: "held" }));
  expect(screen.getByRole("button", { name: "Raise defect for this held load" })).toBeTruthy();
  unmount();
  const failed = show(scheduledLoad({ id: "failed-1", status: "failed_rolled_back", failure: "Synthetic." }));
  expect(screen.getByRole("button", { name: "Raise defect for this failed load" })).toBeTruthy();
  failed.unmount();
  const released = show(scheduledLoad({ status: "released" }));
  expect(screen.queryByRole("button", { name: /Raise defect/ })).toBeNull();
  released.unmount();
  show(scheduledLoad({ status: "held", purpose: "go_live_test" }));
  expect(screen.queryByRole("button", { name: /Raise defect/ })).toBeNull();
});

// Phase 7.26: a new file is the backend team's (Olive); Load now is operations' (Eden). Neither is hidden from the other as data.
const as = (roles: string[]) => renderWithTheme(
  <LoadsSection page={feedPage({ loads: [scheduledLoad()] })} devUser="x" roles={roles} onChange={vi.fn()} onMessage={vi.fn()}
                onError={vi.fn()} />);

test("the backend team may store a new file but not press Load now", () => {
  as(["backend_team", "data_owner"]);
  expect(screen.getByTestId("reupload-file")).toBeTruthy();
  expect(screen.queryByTestId("load-now")).toBeNull();
  expect(screen.getByText(/Only operations loads a feed by hand/)).toBeTruthy();
});

test("operations is offered Load now (here the feed has no go-live yet, so it says so); without the backend team role it may not store a file", () => {
  as(["exception_manager", "operations"]);
  expect(screen.getByText(/Load now needs a go-live first/)).toBeTruthy(); // the fixture has no go-live; the demo story presses it
  expect(screen.queryByTestId("reupload-file")).toBeNull();
});

test("a rerun says which load it reruns and why", () => {
  show(scheduledLoad({ rerun_of_load_id: "00000000-0000-4000-8000-0000000000aa", rerun_reason: "Waived the volumes." }));
  expect(screen.getByTestId("rerun-of").textContent).toContain("Rerun of load 00000000");
  expect(screen.getByTestId("rerun-of").textContent).toContain("Waived the volumes.");
});
