import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { queryResult, renderWithTheme, reply, savedQuery, stubFetch } from "../test/fixtures";
import SavedQueriesView from "./SavedQueriesView";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const LIST = "GET /api/consumer/saved-queries";
const SAVED = savedQuery();
const RUN = `POST /api/consumer/saved-queries/${SAVED.id}/run`;

function show() {
  renderWithTheme(<SavedQueriesView devUser="dev-requester" />);
}

const row = (id = SAVED.id) => within(screen.getByTestId(`saved-row-${id}`));

test("each saved query shows its name, product, what it asks for, version and last run, with its three actions", async () => {
  stubFetch({ [LIST]: [{ ...SAVED, last_run_at: "2026-11-19T08:30:00Z" }, savedQuery({ id: "s2", name: "Everything", version: 1 })] });
  show();
  expect(await screen.findByRole("heading", { level: 1, name: "My saved queries" })).toBeTruthy();
  const first = row();
  expect(first.getByText("High coupons")).toBeTruthy();
  expect((first.getByRole("link", { name: "demo_bond_terms" }) as HTMLAnchorElement).getAttribute("href")).toBe("#/product/demo_bond_terms");
  expect(first.getByText("2 columns · 1 filter")).toBeTruthy();
  expect(first.getByText("v2")).toBeTruthy();
  expect(first.getByText("2026-11-19 08:30 UTC")).toBeTruthy();
  expect(row("s2").getByText("Never")).toBeTruthy();
  expect(first.getByRole("button", { name: "Run on latest data" })).toBeTruthy();
  expect((first.getByRole("link", { name: "Edit" }) as HTMLAnchorElement).getAttribute("href")).toBe(`#/product/demo_bond_terms/edit/${SAVED.id}`);
  expect(first.getByRole("button", { name: "Archive" })).toBeTruthy();
});

test("with nothing saved the page says how to save one", async () => {
  stubFetch({ [LIST]: [] });
  show();
  const empty = await screen.findByTestId("saved-empty");
  expect(empty.textContent).toContain("You have no saved queries yet. Open a product, choose Ask for a part and press Save query.");
  expect((within(empty).getByRole("link", { name: "catalogue" }) as HTMLAnchorElement).getAttribute("href")).toBe("#/catalogue");
});

test("Run on latest data runs the latest version and shows the result under the list", async () => {
  const stub = stubFetch({ [LIST]: [SAVED], [RUN]: queryResult() });
  show();
  await screen.findByTestId("saved-list");
  fireEvent.click(row().getByRole("button", { name: "Run on latest data" }));
  expect((await screen.findByTestId("result-saved")).textContent).toBe('Result of "High coupons", version 2');
  expect(screen.getByRole("button", { name: "Save as new query" })).toBeTruthy();
  expect(JSON.parse(String((stub.mock.calls.at(-1)![1] as RequestInit).body))).toEqual({ drop: [] });
});

const REMOVED = savedQuery({ status: "columns_removed", removed: ["ghost"] });
const REMOVED_REFUSAL = { detail: { outcome: "columns_removed", columns: [{ key: "ghost", label: "Ghost ratio", in_filter: true, in_sort: false }] } };

test("a column that left the product is said, nothing runs, and Run without them runs after the user confirms", async () => {
  const answers = [reply(409, REMOVED_REFUSAL), queryResult({ dropped: ["ghost"] })];
  const stub = stubFetch({ [LIST]: [REMOVED], [`POST /api/consumer/saved-queries/${REMOVED.id}/run`]: () => answers.shift() });
  show();
  expect((await screen.findByTestId("saved-removed-" + REMOVED.id)).textContent).toContain("Column removed: ghost");
  fireEvent.click(row(REMOVED.id).getByRole("button", { name: "Run on latest data" }));
  const panel = await screen.findByTestId("saved-removed");
  expect(panel.textContent).toContain("These columns are not in demo_bond_terms any more: Ghost ratio (also used in a filter).");
  expect(panel.textContent).toContain("It can run without them, so more rows may match.");
  expect(screen.queryByTestId("query-result")).toBeNull(); // nothing ran
  fireEvent.click(within(panel).getByRole("button", { name: "Run without them" }));
  expect(await screen.findByTestId("result-dropped")).toBeTruthy();
  expect(JSON.parse(String((stub.mock.calls.at(-1)![1] as RequestInit).body))).toEqual({ drop: ["ghost"] });
  expect(screen.queryByTestId("saved-removed")).toBeNull();
});

test("Cancel on the removed-columns panel runs nothing", async () => {
  const stub = stubFetch({ [LIST]: [REMOVED], [`POST /api/consumer/saved-queries/${REMOVED.id}/run`]: reply(409, REMOVED_REFUSAL) });
  show();
  await screen.findByTestId("saved-list");
  fireEvent.click(row(REMOVED.id).getByRole("button", { name: "Run on latest data" }));
  fireEvent.click(within(await screen.findByTestId("saved-removed")).getByRole("button", { name: "Cancel" }));
  expect(screen.queryByTestId("saved-removed")).toBeNull();
  expect(stub).toHaveBeenCalledTimes(2); // the list, and the one refused run
});

test("a revoked grant shows the route and stops Run and Edit; a vanished product stops them but not Archive", async () => {
  stubFetch({ [LIST]: [
    savedQuery({ id: "r1", name: "Restricted", status: "not_entitled", route: "Ask Olly Owner for access to Bond terms" }),
    savedQuery({ id: "g1", name: "Gone", status: "product_gone", product_code: "vanished" }),
    savedQuery({ id: "n1", name: "Empty", status: "no_released_data" }),
  ] });
  show();
  await screen.findByTestId("saved-list");
  expect(row("r1").getByText("Ask Olly Owner for access to Bond terms")).toBeTruthy();
  expect((row("r1").getByRole("button", { name: "Run on latest data" }) as HTMLButtonElement).disabled).toBe(true);
  expect(row("r1").queryByRole("link", { name: "Edit" })).toBeNull();
  expect(row("g1").getByText("This product no longer exists.")).toBeTruthy();
  expect((row("g1").getByRole("button", { name: "Run on latest data" }) as HTMLButtonElement).disabled).toBe(true);
  expect((row("g1").getByRole("button", { name: "Archive" }) as HTMLButtonElement).disabled).toBe(false);
  expect(row("n1").getByText("No data has been released for this product yet.")).toBeTruthy();
});

test("Archive asks first, then hides the query and says so; Cancel keeps it", async () => {
  const stub = stubFetch({ [LIST]: [SAVED], [`POST /api/consumer/saved-queries/${SAVED.id}/archive`]: { outcome: "archived" } });
  show();
  await screen.findByTestId("saved-list");
  fireEvent.click(row().getByRole("button", { name: "Archive" }));
  const dialog = await screen.findByRole("dialog");
  expect(dialog.textContent).toContain('Archive "High coupons"?');
  expect(dialog.textContent).toContain("It disappears from this list. Its past runs stay in the audit.");
  fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(screen.getByTestId(`saved-row-${SAVED.id}`)).toBeTruthy();
  fireEvent.click(row().getByRole("button", { name: "Archive" }));
  fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Archive" }));
  await waitFor(() => expect(screen.queryByTestId(`saved-row-${SAVED.id}`)).toBeNull());
  expect(screen.getByRole("status").textContent).toContain('Archived "High coupons".');
  expect(stub.mock.calls.map(([u, i]) => `${(i as RequestInit | undefined)?.method ?? "GET"} ${String(u)}`)).toContain(
    `POST /api/consumer/saved-queries/${SAVED.id}/archive`);
});

// ---- Save as API (phase 7.34, T2)

const KEYS = `GET /api/consumer/saved-queries/${SAVED.id}/api-keys`;
const CREATE = `POST /api/consumer/saved-queries/${SAVED.id}/api-keys`;
const SECRET = "k_7Qm3xVvB8sZr2LpN0aYtUe5WcHdFgJiKoPq1Rs9Tu4";
const KEY = { id: "00000000-0000-4000-8000-0000000000e1", label: "Risk system", created_at: "2026-12-01T09:00:00Z",
              last_used_at: "2026-12-02T10:15:00Z", revoked: false, revoked_at: null };

async function openApi() {
  await screen.findByTestId("saved-list");
  fireEvent.click(row().getByRole("button", { name: "API" }));
  return screen.findByTestId("api-keys");
}

test("Create API key shows the key once, with a copy button, and never again", async () => {
  const writeText = vi.fn(async () => undefined);
  vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
  const created = { outcome: "api_key_created", id: KEY.id, label: "Risk system", created_at: KEY.created_at, key: SECRET };
  const lists = [{ outcome: "api_keys_listed", saved_query_id: SAVED.id, keys: [] },
                 { outcome: "api_keys_listed", saved_query_id: SAVED.id, keys: [{ ...KEY, last_used_at: null }] }];
  const stub = stubFetch({ [LIST]: [SAVED], [KEYS]: () => lists.shift() ?? lists[0], [CREATE]: created });
  show();
  const panel = within(await openApi());
  expect(panel.getByText(`GET /api/market/v1/saved-queries/${SAVED.id}/data?format=json`)).toBeTruthy();
  fireEvent.change(panel.getByLabelText("Key label"), { target: { value: "Risk system" } });
  fireEvent.click(panel.getByRole("button", { name: "Create API key" }));
  const shown = await screen.findByTestId("api-key-new");
  expect(within(shown).getByText(SECRET)).toBeTruthy();
  expect(shown.textContent).toContain("This key is shown once. Copy it now.");
  fireEvent.click(within(shown).getByRole("button", { name: "Copy" }));
  await waitFor(() => expect(writeText).toHaveBeenCalledWith(SECRET));
  expect(JSON.parse(String((stub.mock.calls.find(([u, i]) => String(u).endsWith("/api-keys") && (i as RequestInit)?.method === "POST")![1] as RequestInit).body)))
    .toEqual({ label: "Risk system" });
  fireEvent.click(within(shown).getByRole("button", { name: "Done" }));
  await waitFor(() => expect(screen.queryByTestId("api-key-new")).toBeNull());
  expect(screen.queryByText(SECRET)).toBeNull();
  fireEvent.click(row().getByRole("button", { name: "API" })); // closed, then opened again: the key is not there
  fireEvent.click(row().getByRole("button", { name: "API" }));
  await screen.findByTestId("api-keys");
  expect(screen.queryByText(SECRET)).toBeNull();
});

test("the keys are listed with their label, created and last used, never the key", async () => {
  stubFetch({ [LIST]: [SAVED], [KEYS]: { outcome: "api_keys_listed", saved_query_id: SAVED.id,
    keys: [KEY, { ...KEY, id: "e2", label: "Old feed", last_used_at: null, revoked: true, revoked_at: "2026-12-03T08:00:00Z" }] } });
  show();
  await openApi();
  const one = within(await screen.findByTestId(`api-key-${KEY.id}`));
  expect(one.getByText("Risk system")).toBeTruthy();
  expect(one.getByText("2026-12-01 09:00 UTC")).toBeTruthy();
  expect(one.getByText("2026-12-02 10:15 UTC")).toBeTruthy();
  expect(one.getByText("Active")).toBeTruthy();
  const two = within(screen.getByTestId("api-key-e2"));
  expect(two.getByText("Never")).toBeTruthy();
  expect(two.getByText("Revoked")).toBeTruthy();
  expect(two.queryByRole("button", { name: "Revoke" })).toBeNull();
});

test("Revoke revokes one key and the list says Revoked", async () => {
  const lists = [{ outcome: "api_keys_listed", saved_query_id: SAVED.id, keys: [KEY] },
                 { outcome: "api_keys_listed", saved_query_id: SAVED.id, keys: [{ ...KEY, revoked: true, revoked_at: "2026-12-03T08:00:00Z" }] }];
  const stub = stubFetch({ [LIST]: [SAVED], [KEYS]: () => lists.shift() ?? lists[0],
                           [`POST /api/consumer/api-keys/${KEY.id}/revoke`]: { outcome: "api_key_revoked", id: KEY.id } });
  show();
  await openApi();
  fireEvent.click(within(await screen.findByTestId(`api-key-${KEY.id}`)).getByRole("button", { name: "Revoke" }));
  await waitFor(() => expect(within(screen.getByTestId(`api-key-${KEY.id}`)).getByText("Revoked")).toBeTruthy());
  expect(stub.mock.calls.map(([u, i]) => `${(i as RequestInit | undefined)?.method ?? "GET"} ${String(u)}`)).toContain(
    `POST /api/consumer/api-keys/${KEY.id}/revoke`);
});
