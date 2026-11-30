import { cleanup, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { Lineage } from "../api";
import { FEED_ID, feedPage, feedRoutes, renderWithTheme, stubFetch, USERS } from "../test/fixtures";
import FeedView from "./FeedView";
import ImpactTab from "./ImpactTab";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const PATH = `GET /api/amaze/feeds/${FEED_ID}/lineage`;
const AT = "2026-11-26T09:00:00Z";
const lineage = (over: Partial<Extract<Lineage, { outcome: "feed_lineage" }>> = {}): Lineage => ({
  outcome: "feed_lineage", feed: { id: FEED_ID, code: "syn_security_master", name: "Security master" },
  file: { source_ref: "uploads/Security_Master.xlsx", last_received_at: AT },
  columns: [
    { source_column: "BEST_DPS", element_key: "dividend_per_share", element_name: "Dividend per share", in_product: true },
    { source_column: "TICKER", element_key: "instrument_id", element_name: "Instrument ID", in_product: true },
    { source_column: "BEST_FCF", element_key: "best_fcf", element_name: "Best free cash flow", in_product: false }],
  product: { code: "syn_security_master", name: "Security master" },
  consumers: [{ user_id: "dev-requester", name: "Riley Requester", reasons: ["asked for “Daily volume”"] }],
  recent_changes: [
    { at: AT, kind: "column_type_changed", severity: "breaking", summary: "BEST_DPS changes type from DOUBLE to VARCHAR.",
      approved_by: "dev-operator", approved_by_name: "Olive Operator", told: 1 },
    { at: "2026-11-25T09:00:00Z", kind: "column_added", severity: "informational", summary: "BEST_FCF is a new column.",
      approved_by: "dev-operator", approved_by_name: "Olive Operator", told: 0 }], ...over });

function show(answer: Lineage) {
  const fetchStub = stubFetch({ [PATH]: answer });
  renderWithTheme(<ImpactTab feedId={FEED_ID} devUser="dev-operator" changed={0} />);
  return fetchStub;
}

test("the lineage is a picture with the same facts as words: file, feed, columns, product, consumers", async () => {
  show(lineage());
  const svg = await screen.findByTestId("lineage-svg");
  expect(svg.getAttribute("role")).toBe("img");
  expect(svg.getAttribute("aria-label")).toContain("syn_security_master");
  for (const text of ["Security_Master.xlsx", "syn_security_master", "BEST_DPS", "Dividend per share", "Riley Requester"]) {
    expect(svg.textContent).toContain(text);
  }
  const words = screen.getByTestId("lineage-words");
  expect(words.textContent).toContain("BEST_DPS → Dividend per share: a column of the product Security master");
  expect(words.textContent).toContain("BEST_FCF → Best free cash flow: not in the product yet");
  expect(words.textContent).toContain("Riley Requester");
});

test("a column the product does not hold yet is drawn apart and said in words, not by colour alone", async () => {
  show(lineage());
  const drawn = await screen.findByTestId("lineage-column-BEST_FCF"); // in the picture: a dashed box
  expect(drawn.getAttribute("data-in-product")).toBe("false");
  expect(drawn.textContent).toContain("not in product");
  expect(screen.getByTestId("lineage-column-BEST_DPS").getAttribute("data-in-product")).toBe("true");
  const said = screen.getByTestId("lineage-word-BEST_FCF"); // and in words
  expect(said.getAttribute("data-in-product")).toBe("false");
  expect(said.textContent).toContain("not in the product yet");
});

test("a feed with no product says nobody consumes it yet", async () => {
  show(lineage({ product: null, consumers: [], columns: [] }));
  expect((await screen.findByTestId("lineage-no-product")).textContent).toContain("no product yet");
});

test("the recent changes name the change, its impact in words, who approved it and how many were told", async () => {
  show(lineage());
  const list = await screen.findByTestId("recent-changes");
  const rows = within(list).getAllByTestId("recent-change");
  expect(rows).toHaveLength(2);
  expect(rows[0].textContent).toContain("BEST_DPS changes type from DOUBLE to VARCHAR.");
  expect(rows[0].textContent).toContain("Breaking");
  expect(rows[0].textContent).toContain("Olive Operator");
  expect(rows[0].textContent).toContain("1 consumer told");
  expect(rows[1].textContent).toContain("Informational");
  expect(rows[1].textContent).toContain("nobody told");
});

test("no change with impact yet is said in words", async () => {
  show(lineage({ recent_changes: [] }));
  expect((await screen.findByTestId("no-recent-changes")).textContent).toContain("No change with impact");
});

test("a feed that cannot be found is said in words", async () => {
  show({ outcome: "dependency_target_not_found", detail: "No feed with id x" });
  expect((await screen.findByTestId("lineage-missing")).textContent).toContain("No feed with id x");
});

test("the feed page has an Impact tab that reads the lineage only when it is opened", async () => {
  const user = USERS[1];
  const fetchStub = stubFetch({ ...feedRoutes(feedPage(), user), [PATH]: lineage() });
  renderWithTheme(<FeedView feedId={FEED_ID} devUser={user.id} me={user} people={{}} canAct={false} canRun={false} canMap
                            changed={0} onChange={() => undefined} />);
  const tab = await screen.findByTestId("feed-tab-impact");
  expect(fetchStub.mock.calls.some(([u]) => String(u).endsWith("/lineage"))).toBe(false);
  tab.click();
  expect(await screen.findByTestId("lineage-svg")).toBeTruthy();
  expect(tab.getAttribute("aria-selected")).toBe("true");
});
