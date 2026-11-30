import { cleanup, fireEvent, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { renderWithTheme, stubFetch } from "../test/fixtures";
import FeedDefects from "./FeedDefects";
import { openDefectWords } from "./defectBits";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Phase 7.25, T6: a feed page's Defects tab. A stubbed API; no model is called.
const SLA = { critical: 1, high: 3, medium: 7, low: 14 };
const COUNTS = { by_status: { open: 0, assigned: 0, in_progress: 0, fixed: 0, verified: 0, closed: 0, rejected: 0, duplicate: 0, wont_fix: 0 },
  by_severity: { critical: 0, high: 0, medium: 0, low: 0 }, active: 0, overdue: 0 };

test("the tab lists only this feed's defects and starts a new defect with the feed filled in", async () => {
  const stub = stubFetch({ "GET /api/amaze/defects?status=active&feed=f1": { outcome: "no_defects", reason: "no_defects_raised", sla_days: SLA, counts: COUNTS },
    "POST /api/amaze/defects": { outcome: "source_not_found", reason: "No feed has the id or code 'x'." } });
  renderWithTheme(<FeedDefects feedId="f1" feedCode="BEST_SEC" devUser="dev-backend-team" people={{}} />);
  expect((await screen.findByTestId("defects-none")).textContent).toBe("No defect has been raised yet.");
  expect(screen.getByTestId("feed-defects").textContent).toContain("Every data defect recorded for BEST_SEC");
  fireEvent.click(screen.getByRole("button", { name: "New defect for this feed" }));
  expect((screen.getByLabelText(/Feed \(code or id/) as HTMLInputElement).value).toBe("BEST_SEC");
  fireEvent.change(screen.getByLabelText(/Title/), { target: { value: "Prices are stale" } });
  fireEvent.click(screen.getByRole("button", { name: "Raise" }));
  await screen.findByRole("alert");
  const call = stub.mock.calls.find(([u]) => String(u) === "/api/amaze/defects")!;
  expect(JSON.parse(String(call[1]!.body))).toMatchObject({ source_kind: "manual", feed: "BEST_SEC", title: "Prices are stale" });
});

test("the open defects are said by severity in words, none as none", () => {
  expect(openDefectWords(undefined)).toBe("none");
  expect(openDefectWords({ by_severity: { critical: 0, high: 0, medium: 0, low: 0 }, total: 0, overdue: 0 })).toBe("none");
  expect(openDefectWords({ by_severity: { critical: 1, high: 0, medium: 3, low: 0 }, total: 4, overdue: 0 })).toBe("4 (1 critical, 3 medium)");
  expect(openDefectWords({ by_severity: { critical: 0, high: 2, medium: 0, low: 0 }, total: 2, overdue: 2 })).toBe("2 (2 high), 2 overdue");
});
