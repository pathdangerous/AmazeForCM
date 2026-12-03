import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { BOND_FORM, productPage, renderWithTheme, reply, savedQuery, stubFetch } from "../test/fixtures";
import ProductView from "./ProductView";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const PAGE = "GET /api/consumer/products/demo_bond_terms";

function show(editId?: string) {
  renderWithTheme(<ProductView devUser="dev-requester" code="demo_bond_terms" editId={editId} />);
}

test("S1: the page says what the data is, who owns it, when it was released (UTC), how big it is and what is in it", async () => {
  stubFetch({ [PAGE]: productPage({ update_frequency: "Updated daily" }) });
  show();
  expect(await screen.findByRole("heading", { name: "Bond terms" })).toBeTruthy();
  expect(screen.getByText("Terms of bonds.")).toBeTruthy();
  expect(screen.getByTestId("product-owner").textContent).toBe("Owner: Olly Owner");
  expect(screen.getByTestId("product-freshness").textContent).toBe("Updated daily, last released 2026-11-18 12:44 UTC");
  expect(screen.getByText("150 rows · 2 columns")).toBeTruthy();
  const dictionary = screen.getByTestId("product-dictionary");
  expect(within(dictionary).getAllByRole("row")).toHaveLength(3); // header + 2 columns
  expect(dictionary.textContent).toContain("Yearly interest rate.");
  expect(dictionary.textContent).toContain("percent");
  expect(screen.getByRole("heading", { name: "Columns and definitions" })).toBeTruthy();
});

test("S1: no raw rows are asked for: opening a product reads the page and nothing else", async () => {
  const stub = stubFetch({ [PAGE]: productPage() });
  show();
  await screen.findByTestId("get-data");
  expect(stub.mock.calls.map(([u]) => String(u))).toEqual(["/api/consumer/products/demo_bond_terms"]);
  expect(screen.queryByTestId("product-preview")).toBeNull();
  expect(screen.queryByText(/Preview/)).toBeNull();
});

test("S1: a one-time load says released, and a product with no schedule says last released", async () => {
  stubFetch({ [PAGE]: productPage({ update_frequency: "One-time load" }) });
  show();
  expect((await screen.findByTestId("product-freshness")).textContent).toBe("One-time load, released 2026-11-18 12:44 UTC");
  cleanup();
  stubFetch({ [PAGE]: productPage({ update_frequency: null }) });
  show();
  expect((await screen.findByTestId("product-freshness")).textContent).toBe("Last released 2026-11-18 12:44 UTC");
});

test("phase 7.9: a paused product says since when it is not updating, and still shows its last release", async () => {
  stubFetch({ [PAGE]: productPage({ paused_since: "2026-11-20T09:30:00" }) });
  show();
  expect((await screen.findByTestId("product-paused")).textContent).toBe("Paused: not updating since 20 Nov 2026, 09:30");
  expect(screen.getByTestId("product-dictionary")).toBeTruthy();
  expect(screen.getByTestId("get-data")).toBeTruthy(); // the product is still usable
});

test("phase 7.9: a product that is not paused shows no paused note", async () => {
  stubFetch({ [PAGE]: productPage() });
  show();
  await screen.findByRole("heading", { name: "Bond terms" });
  expect(screen.queryByTestId("product-paused")).toBeNull();
});

test("phase 7.22: the page names the source columns that are not loaded, and a product that leaves nothing out shows no note", async () => {
  stubFetch({ [PAGE]: productPage({ not_loaded: { ignored: ["Scratch"], waiting_for_glossary: ["Coupon"] } }) });
  show();
  const box = await screen.findByTestId("product-not-loaded");
  expect(box.textContent).toContain("Left out, not loaded: Scratch");
  expect(box.textContent).toContain("Waiting for glossary (not loaded yet): Coupon");
  cleanup();
  stubFetch({ [PAGE]: productPage() });
  show();
  await screen.findByRole("heading", { name: "Bond terms" });
  expect(screen.queryByTestId("product-not-loaded")).toBeNull();
});

test("not entitled: the route replaces Get this data, and the columns are still shown", async () => {
  stubFetch({ [PAGE]: productPage({ access: "not_entitled_visible", route: "Ask Olly Owner for access to Bond terms" }) });
  show();
  expect((await screen.findByTestId("product-route")).textContent).toContain("Ask Olly Owner for access to Bond terms");
  expect(screen.queryByTestId("get-data")).toBeNull();
  expect(screen.getByTestId("product-dictionary")).toBeTruthy();
});

test("nothing released yet: said in words, with no way to get data", async () => {
  stubFetch({ [PAGE]: productPage({ freshness: null }) });
  show();
  expect((await screen.findByTestId("product-no-data")).textContent).toBe("No data has been released for this product yet.");
  expect(screen.getByTestId("product-freshness").textContent).toBe("Not released yet");
  expect(screen.queryByTestId("get-data")).toBeNull();
});

test("a product that does not exist says so and links back to the catalogue", async () => {
  stubFetch({ [PAGE]: reply(404, { detail: "Product not found" }) });
  show();
  const note = await screen.findByTestId("product-missing");
  expect(note.textContent).toContain("This product does not exist or was removed.");
  expect((within(note).getByRole("link") as HTMLAnchorElement).getAttribute("href")).toBe("#/catalogue");
});

test("another failure is shown and can be tried again", async () => {
  const answers = [reply(500, { detail: "boom" }), productPage()];
  stubFetch({ [PAGE]: () => answers.shift() });
  show();
  expect((await screen.findByTestId("error")).textContent).toContain("boom");
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByRole("heading", { name: "Bond terms" })).toBeTruthy();
});

test("editing a saved query opens the builder on its chips", async () => {
  const saved = savedQuery();
  stubFetch({ [PAGE]: productPage(), "GET /api/consumer/saved-queries": [saved], [`${PAGE}/query/form`]: BOND_FORM });
  show(saved.id);
  expect(await screen.findByLabelText("Query name")).toBeTruthy();
  expect(await screen.findByRole("button", { name: "Edit filter Coupon > 4" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Save as version 3" })).toBeTruthy();
});

test("a saved query that is not there is said, with the way back", async () => {
  stubFetch({ [PAGE]: productPage(), "GET /api/consumer/saved-queries": [] });
  show("00000000-0000-4000-8000-0000000000ff");
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("This saved query was not found.");
  expect((within(alert).getByRole("link") as HTMLAnchorElement).getAttribute("href")).toBe("#/saved");
  expect(screen.queryByTestId("get-data")).toBeNull();
});

test("7.30: the page names a column on hold", async () => {
  stubFetch({ [PAGE]: productPage({ not_loaded: { ignored: [], waiting_for_glossary: [], on_hold: ["Coupon"] } }) });
  show();
  expect((await screen.findByTestId("product-not-loaded")).textContent).toContain("On hold: not loaded, decision pending: Coupon");
});
