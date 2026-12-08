import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { Workspace } from "../../api";
import { itemActions, renderWithTheme, SESSION_ID, stepInputs } from "../../test/fixtures";
import AddItem from "./AddItem";

// Phase 7.38, T3: Add rule -> Describe it. The agent turns words into chips; code writes the SQL (the Query panel, read only);
// Preview affected rows shows every flagged row, paged; Add item only after a preview of the current chips.

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const BASE = `/api/amaze/onboardings/${SESSION_ID}`;
const SPEC_ID = "00000000-0000-4000-8000-0000000000e1";
const PREVIEW_ID = "00000000-0000-4000-8000-0000000000e2";
const TEMPLATE = { template: "not_negative", rule_key: "price_not_negative", description: "Price is not negative.",
                   sql: "SELECT _row FROM curated WHERE price < 0", element_keys: ["price"] };
const lotSql = (n: string) => `SELECT _row FROM curated WHERE ("lot_size" IS NOT NULL AND "lot_size" % ${n} <> 0)`;
const condition = (value: string) => ({ kind: "value", column: "lot_size", op: "multiple_of", value, value2: null, values: [],
                                        other_column: null, columns: [], feed_code: null, element_key: null });
const spec = (value: string) => ({ combine: "all", conditions: [condition(value)] });
const compiled = (value: string) => ({ outcome: "rule_compiled", sql: lotSql(value), element_keys: ["lot_size"], references: [] });
const BUILT = {
  outcome: "rule_spec_built", proposal_id: SPEC_ID, log_id: "l", spec: spec("100"), rule_key: "lot_size_in_whole_lots",
  description: "Lot size is a multiple of 100.", notes: ['Could not map: "and be sensible"'], query: compiled("100"),
  columns: [{ key: "isin", data_type: "string" }, { key: "lot_size", data_type: "integer" }], references: [],
  operators: { string: ["=", "!=", "in", "contains", "starts_with", "is_null", "not_null"],
               integer: ["=", "!=", "<", "<=", ">", ">=", "between", "in", "is_null", "not_null", "multiple_of"] },
  comparisons: { string: ["=", "!="], integer: ["=", "!=", "<", "<=", ">", ">="] },
};
const row = (n: number) => ({ row: n, values: { lot_size: 100, isin: `XS${n}` }, passes: false, waived: false });
const rowsShown = (page: number, rows: number[]) => ({
  outcome: "rows_shown", rule: { rule_key: "lot_size_in_whole_lots", description: "d", sql: lotSql("1000"), element_keys: ["lot_size"] },
  source: "draft", load_id: null, columns: [{ key: "lot_size", affected: true }, { key: "isin", affected: false }],
  rows: rows.map(row), counts: { rows: 80, failing: 20, waived: 0, shown: 20 }, page, size: 8,
  distribution: { column: "lot_size", values: [{ value: "100", rows: 20 }], others: 0 },
});

type Call = { key: string; body: Record<string, unknown> | null };

function stub(builds: unknown[] = [BUILT]): Call[] {
  const calls: Call[] = [];
  let nextBuild = 0;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const key = `${(init?.method ?? "GET").toUpperCase()} ${String(input)}`;
    const body = init?.body ? JSON.parse(String(init.body)) as Record<string, unknown> : null;
    calls.push({ key, body });
    const value = () => ((body?.spec as { conditions: { value: string }[] }).conditions[0].value);
    const answers: Record<string, () => unknown> = {
      [`POST ${BASE}/rule-specs`]: () => builds[Math.min(nextBuild++, builds.length - 1)],
      [`POST ${BASE}/rule-specs/compile`]: () => compiled(value()),
      [`POST ${BASE}/rule-specs/${SPEC_ID}/preview`]: () => ({ outcome: "rule_previewed", preview_id: PREVIEW_ID,
                                                               sql: lotSql(value()), rows: rowsShown(1, [1, 2, 3, 4, 5, 6, 7, 8]) }),
      [`GET ${BASE}/rule-previews/${PREVIEW_ID}/rows?page=2&size=25`]: () => rowsShown(2, [9, 10, 11, 12, 13, 14, 15, 16]),
      [`POST ${BASE}/rule-specs/${SPEC_ID}/abandon`]: () => ({ outcome: "rule_spec_abandoned", proposal_id: SPEC_ID }),
    };
    const answer = answers[key] as (() => unknown) | undefined;
    return new Response(JSON.stringify(answer ? answer() : { detail: `not stubbed: ${key}` }),
                        { status: answer ? 200 : 404, headers: { "Content-Type": "application/json" } });
  }));
  return calls;
}

const ws = { session: { id: SESSION_ID }, inputs: stepInputs({ rule_templates: [TEMPLATE] }) } as unknown as Workspace;

function mount(addFn = vi.fn().mockResolvedValue(true), builds: unknown[] = [BUILT]) {
  const calls = stub(builds);
  renderWithTheme(<AddItem step="rules" ws={ws} actions={itemActions({ add: addFn })} devUser="dev-operator" />);
  fireEvent.click(screen.getByRole("button", { name: "Add rule" }));
  return { calls, addFn };
}

async function built() {
  fireEvent.change(screen.getByLabelText("Describe the rule"), { target: { value: "lot size is a multiple of 100 and be sensible" } });
  fireEvent.click(screen.getByRole("button", { name: "Build rule" }));
  return screen.findByRole("group", { name: "Condition 1" });
}

const addButton = () => screen.getByRole("button", { name: "Add item" }) as HTMLButtonElement;
const query = () => screen.getByTestId("rule-query").textContent;

test("Describe it is the default way, beside Pick a template and Write the SQL myself", () => {
  mount();
  const how = screen.getByLabelText("How") as HTMLSelectElement;
  expect(how.value).toBe("describe");
  expect([...how.options].map((o) => o.text)).toEqual(["Describe it", "Pick a template", "Write the SQL myself"]);
  expect(screen.getByLabelText("Describe the rule")).toBeTruthy();
  expect(screen.queryByLabelText("SQL")).toBeNull();
  expect(screen.getByText(/An empty value passes every condition except "must be present" and "must be empty"/)).toBeTruthy();
});

test("Build rule shows the chips, the agent's notes, an editable key and description, and the read-only query", async () => {
  const { calls } = mount();
  const chip = await built();
  expect(calls[0]).toEqual({ key: `POST ${BASE}/rule-specs`, body: { request: "lot size is a multiple of 100 and be sensible" } });
  expect((within(chip).getByLabelText("Column") as HTMLSelectElement).value).toBe("lot_size");
  expect((within(chip).getByLabelText("Check") as HTMLSelectElement).value).toBe("multiple_of");
  expect((within(chip).getByLabelText("Value") as HTMLInputElement).value).toBe("100");
  expect(screen.getByRole("list", { name: "Notes from the agent" }).textContent).toContain("and be sensible");
  expect((screen.getByLabelText("Rule key") as HTMLInputElement).value).toBe("lot_size_in_whole_lots");
  expect((screen.getByLabelText("Description") as HTMLInputElement).value).toBe("Lot size is a multiple of 100.");
  const panel = screen.getByRole("region", { name: "Query" });
  expect(query()).toBe(lotSql("100"));
  expect(within(panel).queryByRole("textbox")).toBeNull();
  expect(within(panel).getByRole("button", { name: "Copy" })).toBeTruthy();
});

test("a chip edit is compiled by code with no new model call, and the query follows it", async () => {
  const { calls } = mount();
  const chip = await built();
  fireEvent.change(within(chip).getByLabelText("Value"), { target: { value: "1000" } });
  await waitFor(() => expect(query()).toBe(lotSql("1000")));
  expect(calls.filter((c) => c.key === `POST ${BASE}/rule-specs`)).toHaveLength(1); // one model call, at Build rule
  expect(calls.at(-1)).toEqual({ key: `POST ${BASE}/rule-specs/compile`, body: { spec: spec("1000") } });
});

test("Add item waits for the preview of the current chips, and an edit after it disables Add item again", async () => {
  const { calls, addFn } = mount();
  const chip = await built();
  expect(addButton().disabled).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Preview affected rows" }));
  expect(await screen.findByText("Flags 20 of 80 rows")).toBeTruthy();
  expect(addButton().disabled).toBe(false);
  fireEvent.change(within(chip).getByLabelText("Value"), { target: { value: "1000" } });
  await waitFor(() => expect(query()).toBe(lotSql("1000")));
  expect(addButton().disabled).toBe(true);
  expect(screen.queryByText("Flags 20 of 80 rows")).toBeNull(); // the preview is cleared
  fireEvent.click(screen.getByRole("button", { name: "Preview affected rows" }));
  await screen.findByText("Flags 20 of 80 rows");
  expect(calls.at(-1)).toEqual({ key: `POST ${BASE}/rule-specs/${SPEC_ID}/preview`, body: { spec: spec("1000"), size: 25 } });
  fireEvent.change(screen.getByLabelText("Rule key"), { target: { value: "lot_size_in_thousands" } });
  expect(addButton().disabled).toBe(false); // the key and description are not the rule's SQL
  fireEvent.click(addButton());
  await waitFor(() => expect(addFn).toHaveBeenCalledWith({
    kind: "rule", spec: spec("1000"), built_from: SPEC_ID, rule_key: "lot_size_in_thousands",
    description: "Lot size is a multiple of 100." }));
});

test("the preview lists every flagged row with its row number, paged, with the values and Show all columns", async () => {
  const { calls } = mount();
  await built();
  fireEvent.click(screen.getByRole("button", { name: "Preview affected rows" }));
  await screen.findByText("Flags 20 of 80 rows");
  const values = screen.getByRole("table", { name: "Failing values of lot_size" });
  expect(within(values).getAllByRole("row").map((r) => r.textContent)).toEqual(["ValueRows", "10020"]);
  const rows = screen.getByRole("region", { name: "Rows checked by the rule" });
  expect(within(rows).getAllByRole("columnheader").map((h) => h.textContent?.trim().replace(" (a column of the rule)", "")))
    .toEqual(["Row", "lot_size"]);
  expect(within(rows).getAllByRole("row").slice(1).map((r) => within(r).getAllByRole("cell")[0].textContent))
    .toEqual(["1", "2", "3", "4", "5", "6", "7", "8"]);
  fireEvent.click(screen.getByLabelText("Show all columns"));
  expect(within(rows).getAllByRole("columnheader")).toHaveLength(3);
  expect(screen.getByText("Page 1 of 3")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Next page" }));
  await screen.findByText("Page 2 of 3");
  expect(calls.at(-1)?.key).toBe(`GET ${BASE}/rule-previews/${PREVIEW_ID}/rows?page=2&size=25`);
  expect(within(screen.getByRole("region", { name: "Rows checked by the rule" })).getAllByRole("row")[1].textContent)
    .toContain("9");
});

test("a list of values follows its chip: after a chip is removed, and after Build rule again", async () => {
  const inChip = (column: string, values: string[]) => ({ ...condition("x"), column, op: "in", value: null, values });
  const two = { ...BUILT, spec: { combine: "all", conditions: [inChip("isin", ["XS1", "XS2"]), inChip("isin", ["XS3"])] } };
  const again = { ...BUILT, proposal_id: "00000000-0000-4000-8000-0000000000e3",
                  spec: { combine: "all", conditions: [inChip("isin", ["XS9"])] } };
  mount(undefined, [two, again]);
  const first = await built();
  expect((within(first).getByLabelText("Values") as HTMLInputElement).value).toBe("XS1, XS2");
  fireEvent.click(within(first).getByRole("button", { name: "Remove condition" }));
  await waitFor(() => expect((within(screen.getByRole("group", { name: "Condition 1" })).getByLabelText("Values") as HTMLInputElement)
    .value).toBe("XS3"));
  fireEvent.click(screen.getByRole("button", { name: "Build rule" }));
  await waitFor(() => expect((within(screen.getByRole("group", { name: "Condition 1" })).getByLabelText("Values") as HTMLInputElement)
    .value).toBe("XS9"));
});

test("Cancel abandons the spec the agent proposed; a rule that was added is not abandoned", async () => {
  const { calls } = mount();
  await built();
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(calls.at(-1)?.key).toBe(`POST ${BASE}/rule-specs/${SPEC_ID}/abandon`));
  cleanup();
  const added = mount();
  await built();
  fireEvent.click(screen.getByRole("button", { name: "Preview affected rows" }));
  await screen.findByText("Flags 20 of 80 rows");
  fireEvent.click(addButton());
  await waitFor(() => expect(added.addFn).toHaveBeenCalled());
  await waitFor(() => expect(screen.queryByRole("button", { name: "Build rule" })).toBeNull()); // the form closed
  expect(added.calls.some((c) => c.key.endsWith("/abandon"))).toBe(false);
});
