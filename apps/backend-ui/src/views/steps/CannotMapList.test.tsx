import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { ONBOARDING_STEPS } from "../../api";
import { cannotMapColumn, glossaryItem, itemActions, mappingItem, renderWithTheme, workspace } from "../../test/fixtures";
import type { ItemActions } from "./shared";
import GlossaryPanel from "./GlossaryPanel"; // 7.31c: the choice is made at Glossary requests

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function show(cannotMap = [cannotMapColumn(), cannotMapColumn({ column: "Sector", reason: "type_does_not_fit" })],
              actions: ItemActions = itemActions({ cannotMap: vi.fn() })) {
  const ws = workspace("glossary", "ready", { items: [], cannot_map: cannotMap, can_approve: false,
                                               blocked_by: "2 columns cannot be mapped" });
  renderWithTheme(<GlossaryPanel ws={ws} items={ws.items} actions={actions} />);
  return actions;
}

test("7.31c: three buttons per undecided column", () => {
  show();
  for (const column of ["Coupon", "Sector"]) {
    const row = screen.getByTestId(`cannot-map-${column}`);
    expect(within(row).getAllByRole("button").map((b) => b.textContent)).toEqual(
      ["Request glossary element", "Ignore", "Hold (decide later)"]);
  }
});

test("7.31c: the mapping card renders under the approved element, in the column's own block", () => {
  const element = glossaryItem({ status: "approved", pre_accepted: false });
  const mapping = mappingItem({ column: "Coupon", pre_accepted: false, needs_decision: true, origin: "manual",
    payload: { source_field: "Coupon", candidates: ["coupon_rate"], recommended: "coupon_rate", reason: "Requested." } });
  const ws = workspace("glossary", "needs_decision", {
    items: [mapping, element], cannot_map: [cannotMapColumn({ state: "requested", glossary_status: "approved" })] });
  renderWithTheme(<GlossaryPanel ws={ws} items={ws.items} actions={itemActions()} />);
  const block = screen.getByTestId("cannot-map-Coupon");
  const cards = [element, mapping].map((i) => within(block).getByTestId(`item-${i.proposal_id}`));
  expect(cards[0].compareDocumentPosition(cards[1]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(cards[1].textContent).toContain("coupon_rate");
  for (const name of ["Approve", "Reject", "Edit"]) expect(within(cards[1]).getByRole("button", { name })).toBeTruthy();
});

test("the order of the steps is mapping, then the glossary requests", () => {
  expect(ONBOARDING_STEPS.slice(0, 4)).toEqual(["upload", "profile", "mapping", "glossary"]);
});

test("a column no element fits is listed as cannot map, with its reason in words, and what to do", () => {
  show();
  const list = screen.getByTestId("cannot-map");
  expect(within(list).getByText(/Cannot map: no glossary element fits/)).toBeTruthy();
  const row = within(list).getByTestId("cannot-map-Coupon");
  expect(row.textContent).toContain("No element is close enough");
  expect(within(list).getByTestId("cannot-map-Sector").textContent).toContain("The type does not fit any element");
  expect(within(row).getByText("Undecided")).toBeTruthy(); // a word, not only a colour
  expect(within(row).getByRole("button", { name: "Ignore Coupon" })).toBeTruthy();
});

test("Ignore sends that one column; Ignore all undecided sends every undecided column", () => {
  const actions = show();
  fireEvent.click(screen.getByRole("button", { name: "Ignore Coupon" }));
  expect(actions.cannotMap).toHaveBeenCalledWith("ignore", ["Coupon"]);
  fireEvent.click(screen.getByRole("button", { name: "Ignore all undecided" }));
  expect(actions.cannotMap).toHaveBeenLastCalledWith("ignore", ["Coupon", "Sector"]);
});

test("Request glossary element sends that column; Request all undecided sends every undecided column", () => {
  const actions = show();
  fireEvent.click(screen.getByRole("button", { name: "Request glossary element for Sector" }));
  expect(actions.cannotMap).toHaveBeenCalledWith("request", ["Sector"]);
  fireEvent.click(screen.getByRole("button", { name: "Request all undecided" }));
  expect(actions.cannotMap).toHaveBeenLastCalledWith("request", ["Coupon", "Sector"]);
});

test("a requested column says where its request stands, in words, and has no buttons", () => {
  show([cannotMapColumn({ state: "requested", glossary_status: "pending" }),
        cannotMapColumn({ column: "Sector", state: "requested", glossary_status: "approved" }),
        cannotMapColumn({ column: "Region", state: "requested", glossary_status: "drafting" })]);
  expect(screen.getByTestId("cannot-map-Coupon").textContent).toContain("Glossary element requested: waiting for the glossary owner");
  expect(screen.getByTestId("cannot-map-Sector").textContent).toContain("approved, its mapping waits for the steward");
  expect(screen.getByTestId("cannot-map-Region").textContent).toContain("being drafted");
  expect(within(screen.getByTestId("cannot-map-Coupon")).queryByRole("button")).toBeNull();
});

test("a request the owner rejected can only be ignored", () => {
  show([cannotMapColumn({ glossary_status: "rejected" })]);
  const row = screen.getByTestId("cannot-map-Coupon");
  expect(row.textContent).toContain("request was rejected");
  expect(within(row).queryByRole("button", { name: /Request glossary element/ })).toBeNull();
  expect(within(row).getByRole("button", { name: "Ignore Coupon" })).toBeTruthy();
});

test("an ignored column says it is left out and has no buttons", () => {
  show([cannotMapColumn({ state: "ignored" })]);
  const row = screen.getByTestId("cannot-map-Coupon");
  expect(row.textContent).toContain("Ignored: left out, not loaded");
  expect(within(row).queryByRole("button")).toBeNull();
  expect(screen.queryByRole("button", { name: "Ignore all undecided" })).toBeNull();
});

test("a read only view shows the list without buttons", () => {
  show(undefined, itemActions({ readOnly: true, cannotMap: vi.fn() }));
  expect(screen.getByTestId("cannot-map-Coupon")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Ignore Coupon" })).toBeNull();
});

test("no cannot-map columns, no list", () => {
  show([]);
  expect(screen.queryByTestId("cannot-map")).toBeNull();
});

test("7.30: Hold (decide later) sends that column", () => {
  const actions = show();
  fireEvent.click(screen.getByRole("button", { name: "Hold Coupon" }));
  expect(actions.cannotMap).toHaveBeenCalledWith("hold", ["Coupon"]);
  expect(screen.getByRole("button", { name: "Hold Coupon" }).textContent).toBe("Hold (decide later)");
});

test("7.30: a held column says so, and can still be requested or ignored but not held again", () => {
  show([cannotMapColumn({ state: "held" })]);
  const row = screen.getByTestId("cannot-map-Coupon");
  expect(row.textContent).toContain("On hold: not loaded, decision pending");
  expect(within(row).getByRole("button", { name: "Ignore Coupon" })).toBeTruthy();
  expect(within(row).getByRole("button", { name: "Request glossary element for Coupon" })).toBeTruthy();
  expect(within(row).queryByRole("button", { name: "Hold Coupon" })).toBeNull();
  expect(screen.getByText("0 undecided")).toBeTruthy();
});
