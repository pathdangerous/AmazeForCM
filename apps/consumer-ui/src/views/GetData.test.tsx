import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { BOND_FORM, PROPOSED, productPage, queryResult, renderWithTheme, reply, savedQuery, stubFetch, WHOLE } from "../test/fixtures";
import GetData from "./GetData";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  window.location.hash = "";
});

const CODE = "/api/consumer/products/demo_bond_terms";
const PAGE = productPage({ columns: ["issuer", "coupon_rate", "maturity", "callable"] });
const FORM = `GET ${CODE}/query/form`;
const RUN = `POST ${CODE}/query/runs`;

function show(props: Partial<Parameters<typeof GetData>[0]> = {}) {
  renderWithTheme(<GetData page={PAGE} devUser="dev-requester" {...props} />);
}

function files() {
  Object.assign(URL, { createObjectURL: vi.fn(() => "blob:test"), revokeObjectURL: vi.fn() });
  return vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
}

test("the whole table is the default and says how much it is and which release it is", () => {
  stubFetch({});
  show();
  expect((screen.getByRole("radio", { name: "Whole table" }) as HTMLInputElement).checked).toBe(true);
  expect(screen.getByTestId("get-whole").textContent).toContain("All 150 rows and 4 columns of the release of 2026-11-18 12:44 UTC.");
  expect(screen.queryByTestId("query-request")).toBeNull();
});

test("choosing the whole table never calls the server", () => {
  const stub = stubFetch({});
  show();
  fireEvent.click(screen.getByRole("radio", { name: "Ask for a part" }));
  fireEvent.click(screen.getByRole("radio", { name: "Whole table" }));
  expect(stub.mock.calls.map(([u]) => String(u))).toEqual([`${CODE}/query/form`]); // only the form, and only for the part
});

test("Show table runs the whole-table spec and shows its result", async () => {
  const stub = stubFetch({ [RUN]: queryResult({}, 150) });
  show();
  fireEvent.click(screen.getByRole("button", { name: "Show table" }));
  expect(await screen.findByTestId("result-count")).toBeTruthy();
  expect(JSON.parse(String((stub.mock.calls[0][1] as RequestInit).body))).toEqual({ spec: WHOLE });
});

test("the whole table downloads as CSV and as Excel, from the product's own URLs", async () => {
  const click = files();
  const stub = stubFetch({});
  stub.mockImplementation(async () => new Response("a,b\n", { status: 200 }));
  show();
  fireEvent.click(screen.getByRole("button", { name: "Download CSV" }));
  await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
  fireEvent.click(screen.getByRole("button", { name: "Download Excel" }));
  await waitFor(() => expect(click).toHaveBeenCalledTimes(2));
  expect(stub.mock.calls.map(([u]) => String(u))).toEqual([`${CODE}/download.csv`, `${CODE}/download.xlsx`]);
});

test("the whole table also downloads as JSON and as text (phase 7.34)", async () => {
  const click = files();
  const stub = stubFetch({});
  stub.mockImplementation(async () => new Response("[]", { status: 200 }));
  show();
  fireEvent.click(screen.getByRole("button", { name: "Download JSON" }));
  await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
  fireEvent.click(screen.getByRole("button", { name: "Download text" }));
  await waitFor(() => expect(click).toHaveBeenCalledTimes(2));
  expect(stub.mock.calls.map(([u]) => String(u))).toEqual([`${CODE}/download.json`, `${CODE}/download.txt`]);
});

test("a table over the download limit says so and offers the part instead, which switches over", async () => {
  stubFetch({
    [`GET ${CODE}/download.csv`]: reply(413, { detail: { outcome: "too_many_rows", matches: 1204331, limit: 200000 } }),
    [FORM]: BOND_FORM,
  });
  show();
  fireEvent.click(screen.getByRole("button", { name: "Download CSV" }));
  const note = await screen.findByTestId("get-limit");
  expect(note.textContent).toContain("This result has 1204331 rows; a download is limited to 200000. Ask for a part instead.");
  fireEvent.click(within(note).getByRole("button", { name: "Ask for a part" }));
  expect((screen.getByRole("radio", { name: "Ask for a part" }) as HTMLInputElement).checked).toBe(true);
  expect(await screen.findByTestId("query-request")).toBeTruthy();
});

test("a query that runs too long says so in words", async () => {
  stubFetch({ [RUN]: reply(408, { detail: { outcome: "timed_out", seconds: 20 } }) });
  show();
  fireEvent.click(screen.getByRole("button", { name: "Show table" }));
  expect((await screen.findByRole("alert")).textContent).toContain("The data took longer than 20 seconds to prepare. Ask for a part instead.");
});

test("Ask for a part loads the form once and shows the builder", async () => {
  const stub = stubFetch({ [FORM]: BOND_FORM });
  show();
  fireEvent.click(screen.getByRole("radio", { name: "Ask for a part" }));
  expect(await screen.findByTestId("query-request")).toBeTruthy();
  fireEvent.click(screen.getByRole("radio", { name: "Whole table" }));
  fireEvent.click(screen.getByRole("radio", { name: "Ask for a part" }));
  expect(stub).toHaveBeenCalledTimes(1);
});

test("a refused form replaces the builder with the way to get access", async () => {
  stubFetch({ [FORM]: reply(403, { detail: { outcome: "not_entitled", route: "Ask Olly Owner for access to Bond terms" } }) });
  show();
  fireEvent.click(screen.getByRole("radio", { name: "Ask for a part" }));
  expect((await screen.findByRole("alert")).textContent).toBe("Ask Olly Owner for access to Bond terms");
  expect(screen.queryByTestId("query-request")).toBeNull();
});

test("a result from the builder is shown under it, and editing a chip marks it out of date", async () => {
  stubFetch({ [FORM]: BOND_FORM, [RUN]: queryResult() });
  show();
  fireEvent.click(screen.getByRole("radio", { name: "Ask for a part" }));
  await screen.findByTestId("query-request");
  fireEvent.click(screen.getByRole("button", { name: "Build it myself" }));
  fireEvent.click(screen.getByRole("button", { name: "Show result" }));
  expect(await screen.findByTestId("result-count")).toBeTruthy();
  expect(screen.queryByText("Out of date: press Show result")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Remove column Maturity" }));
  expect(screen.getByText("Out of date: press Show result")).toBeTruthy();
});

test("editing a saved query starts from its chips and saves the next version, then goes back to the list", async () => {
  const saved = savedQuery({ version: 2 });
  const stub = stubFetch({ [FORM]: BOND_FORM, [`POST /api/consumer/saved-queries/${saved.id}/versions`]: { ...saved, version: 3 } });
  show({ edit: saved });
  await screen.findByTestId("query-request");
  expect(screen.getByLabelText("Query name")).toBeTruthy();
  expect((screen.getByLabelText("Query name") as HTMLInputElement).value).toBe("High coupons");
  expect(screen.getByRole("button", { name: "Edit filter Coupon > 4" })).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Query name"), { target: { value: "Higher coupons" } });
  fireEvent.click(screen.getByRole("button", { name: "Save as version 3" }));
  await waitFor(() => expect(window.location.hash).toBe("#/saved"));
  expect(JSON.parse(String((stub.mock.calls.at(-1)![1] as RequestInit).body))).toEqual({ name: "Higher coupons", spec: PROPOSED });
});
