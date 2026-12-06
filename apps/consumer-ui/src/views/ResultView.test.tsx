import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { PROPOSED, queryResult, renderWithTheme, reply, savedQuery, stubFetch } from "../test/fixtures";
import ResultView from "./ResultView";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const RUN = "/api/consumer/query/runs/00000000-0000-4000-8000-0000000000b1";

function show(props: Partial<Parameters<typeof ResultView>[0]> = {}) {
  renderWithTheme(<ResultView code="demo_bond_terms" devUser="dev-requester" result={queryResult()} spec={PROPOSED} proposalId={null}
    stale={false} saved={null} {...props} />);
}

function files() {
  Object.assign(URL, { createObjectURL: vi.fn(() => "blob:test"), revokeObjectURL: vi.fn() });
  return vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
}

test("the count, the release it was run on and the rows, with the column names the downloads use", () => {
  stubFetch({});
  show();
  expect(screen.getByTestId("result-count").textContent).toBe("3 rows match of 150 in the table");
  expect(screen.getByTestId("result-asof").textContent).toBe("As of the release of 2026-11-18 12:44 UTC (load 3f2a91c4)");
  const grid = within(screen.getByTestId("result-grid"));
  expect(grid.getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Issuer", "Coupon"]);
  expect(grid.getByText("Issuer 1")).toBeTruthy();
  expect(grid.getByText("4.5")).toBeTruthy();
});

test("one matching row says so in the singular", () => {
  stubFetch({});
  show({ result: queryResult({}, 1) });
  expect(screen.getByTestId("result-count").textContent).toBe("1 row matches of 150 in the table");
});

test("a query that ran without a removed column says so, and an edited query is marked out of date", () => {
  stubFetch({});
  show({ result: queryResult({ dropped: ["ghost"] }), stale: true });
  expect(screen.getByTestId("result-dropped").textContent).toContain("Ran without: ghost");
  expect(screen.getByText("Out of date: press Show result")).toBeTruthy();
});

test("no matching row is said in words, the filters stay to be edited and the downloads wait", () => {
  stubFetch({});
  show({ result: queryResult({ rows_matched: 0, page: { ...queryResult().page, rows: [] } }, 0) });
  expect(screen.getByTestId("result-empty").textContent).toBe("No rows match. Try removing a filter.");
  expect((screen.getByRole("button", { name: "Download CSV" }) as HTMLButtonElement).disabled).toBe(true);
  expect((screen.getByRole("button", { name: "Download Excel" }) as HTMLButtonElement).disabled).toBe(true);
});

test("the next page is asked of the server, against the run, and the page numbers follow", async () => {
  const big = queryResult({ rows_matched: 120, page: { ...queryResult().page, rows: Array.from({ length: 50 }, (_, i) => [`First ${i}`, "1.0"]) } }, 120);
  const stub = stubFetch({
    [`GET ${RUN}/page?offset=50&limit=50`]: { outcome: "result_page", run_id: big.run_id, as_of: big.as_of, rows_matched: 120,
      page: { ...big.page, offset: 50, rows: Array.from({ length: 50 }, (_, i) => [`Second ${i}`, "2.0"]) } },
  });
  show({ result: big });
  expect(screen.getByTestId("result-pages").textContent).toContain("Rows 1 to 50 of 120");
  expect((screen.getByRole("button", { name: "Previous page" }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Next page" }));
  expect(await screen.findByText("Second 0")).toBeTruthy();
  expect(screen.getByTestId("result-pages").textContent).toContain("Rows 51 to 100 of 120");
  expect(screen.queryByText("First 0")).toBeNull();
  expect(stub).toHaveBeenCalledTimes(1);
  expect((screen.getByRole("button", { name: "Previous page" }) as HTMLButtonElement).disabled).toBe(false);
});

test("a page that cannot be fetched keeps the page already shown and offers a retry", async () => {
  const big = queryResult({ rows_matched: 120 }, 120);
  stubFetch({ [`GET ${RUN}/page?offset=50&limit=50`]: reply(500, { detail: "boom" }) });
  show({ result: big });
  fireEvent.click(screen.getByRole("button", { name: "Next page" }));
  expect((await screen.findByRole("alert")).textContent).toContain("boom");
  expect(screen.getByText("Issuer 1")).toBeTruthy();
});

test("CSV and Excel are the whole result, fetched from the run", async () => {
  const click = files();
  const stub = stubFetch({});
  stub.mockImplementation(async () => new Response("a,b\n1,2\n", { status: 200 }));
  show();
  fireEvent.click(screen.getByRole("button", { name: "Download CSV" }));
  await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
  fireEvent.click(screen.getByRole("button", { name: "Download Excel" }));
  await waitFor(() => expect(click).toHaveBeenCalledTimes(2));
  expect(stub.mock.calls.map(([u]) => String(u))).toEqual([`${RUN}/download.csv`, `${RUN}/download.xlsx`]);
});

test("the result also downloads as JSON and as text, fetched from the run (phase 7.34)", async () => {
  const click = files();
  const stub = stubFetch({});
  stub.mockImplementation(async () => new Response("[]", { status: 200 }));
  show();
  fireEvent.click(screen.getByRole("button", { name: "Download JSON" }));
  await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
  fireEvent.click(screen.getByRole("button", { name: "Download text" }));
  await waitFor(() => expect(click).toHaveBeenCalledTimes(2));
  expect(stub.mock.calls.map(([u]) => String(u))).toEqual([`${RUN}/download.json`, `${RUN}/download.txt`]);
});

test("a download over the limit is said in words, with the way out", async () => {
  stubFetch({ [`GET ${RUN}/download.csv`]: reply(413, { detail: { outcome: "too_many_rows", matches: 1204331, limit: 200000 } }) });
  show();
  fireEvent.click(screen.getByRole("button", { name: "Download CSV" }));
  expect((await screen.findByRole("alert")).textContent).toBe("This result has 1204331 rows; a download is limited to 200000. Ask for a part instead.");
});

test("Save query asks for a name, saves the spec as it ran, and says where it is", async () => {
  const stub = stubFetch({ "POST /api/consumer/saved-queries": savedQuery({ name: "High coupons", version: 1 }) });
  show({ proposalId: "00000000-0000-4000-8000-0000000000d1" });
  fireEvent.click(screen.getByRole("button", { name: "Save query" }));
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByText("A saved query needs a name.")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Name"), { target: { value: "High coupons" } });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  const confirmation = await screen.findByTestId("save-done");
  expect(confirmation.textContent).toContain('Saved as "High coupons". It is in My saved queries.');
  expect((within(confirmation).getByRole("link", { name: "My saved queries" }) as HTMLAnchorElement).getAttribute("href")).toBe("#/saved");
  const sent = JSON.parse(String((stub.mock.calls.at(-1)![1] as RequestInit).body));
  expect(sent).toEqual({ product_code: "demo_bond_terms", name: "High coupons", spec: PROPOSED, proposal_id: "00000000-0000-4000-8000-0000000000d1" });
});

test("a result opened from a saved query says which one, and saving makes a new query", () => {
  stubFetch({});
  show({ saved: { id: "s1", name: "High coupons", version: 2 } });
  expect(screen.getByTestId("result-saved").textContent).toBe('Result of "High coupons", version 2');
  expect(screen.getByRole("button", { name: "Save as new query" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Save query" })).toBeNull();
});
