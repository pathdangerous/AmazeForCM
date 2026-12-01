import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { BOND_FORM, PROPOSED, queryResult, renderWithTheme, reply, stubFetch, WHOLE } from "../test/fixtures";
import type { QueryProposed, QueryResult, QuerySpec } from "../api";
import QueryBuilder from "./QueryBuilder";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const CODE = "/api/consumer/products/demo_bond_terms";
const PROPOSAL = `POST ${CODE}/query/propose`;
const RUN = `POST ${CODE}/query/runs`;
const REJECT = (id: string) => `POST ${CODE}/query/proposals/${id}/reject`;
const PROPOSED_ANSWER: QueryProposed = {
  outcome: "query_proposed", proposal_id: "00000000-0000-4000-8000-0000000000d1", log_id: "l1", spec: PROPOSED,
  notes: ['Could not map: "in the US"'],
};

type Ran = { result: QueryResult; spec: QuerySpec; proposalId: string | null };

function show(initial?: QuerySpec) {
  const ran: Ran[] = [];
  const edited = vi.fn();
  renderWithTheme(<QueryBuilder code="demo_bond_terms" devUser="dev-requester" form={BOND_FORM} initial={initial}
    onRun={(result, spec, proposalId) => ran.push({ result, spec, proposalId })} onEdited={edited} />);
  return { ran, edited };
}

function ask(text = "Bonds with a coupon above 4: issuer, coupon") {
  fireEvent.change(screen.getByLabelText("Describe the part you need"), { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: "Build my query" }));
}

const chips = (group: string) => within(screen.getByTestId(group));

test("Build my query waits for a request, counts its characters and Build it myself needs none", () => {
  stubFetch({});
  show();
  expect((screen.getByRole("button", { name: "Build my query" }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.change(screen.getByLabelText("Describe the part you need"), { target: { value: "bonds" } });
  expect((screen.getByRole("button", { name: "Build my query" }) as HTMLButtonElement).disabled).toBe(false);
  expect(screen.getByText("5 / 500")).toBeTruthy();
  expect((screen.getByRole("button", { name: "Build it myself" }) as HTMLButtonElement).disabled).toBe(false);
});

test("the proposed query appears as chips, with the note about what could not be mapped, and nothing runs yet", async () => {
  const stub = stubFetch({ [PROPOSAL]: PROPOSED_ANSWER });
  show();
  ask();
  const proposal = await screen.findByTestId("query-proposal");
  expect(proposal.textContent).toContain("Proposed by the query assistant. Nothing runs until you press Show result.");
  expect(screen.getByTestId("query-notes").textContent).toContain('Could not map: "in the US"');
  expect(chips("chips-columns").getByText("Issuer")).toBeTruthy();
  expect(chips("chips-columns").getByText("Coupon")).toBeTruthy();
  expect(chips("chips-filters").getByRole("button", { name: "Edit filter Coupon > 4" })).toBeTruthy();
  expect(stub.mock.calls.map(([u]) => String(u))).toEqual([`${CODE}/query/propose`]); // no run
  const body = JSON.parse(String((stub.mock.calls[0][1] as RequestInit).body));
  expect(body).toEqual({ request: "Bonds with a coupon above 4: issuer, coupon" });
});

test("Build it myself starts with every column and no filter, asks no model and does not say it was proposed", () => {
  const stub = stubFetch({});
  show();
  fireEvent.click(screen.getByRole("button", { name: "Build it myself" }));
  expect(chips("chips-columns").getAllByRole("button", { name: /^Remove column / })).toHaveLength(4);
  expect(screen.queryByText(/Proposed by the query assistant/)).toBeNull();
  expect(stub).not.toHaveBeenCalled();
});

test("an edit starts from a saved query's spec", () => {
  stubFetch({});
  show(PROPOSED);
  expect(chips("chips-columns").getAllByRole("button", { name: /^Remove column / })).toHaveLength(2);
  expect(chips("chips-filters").getByRole("button", { name: "Edit filter Coupon > 4" })).toBeTruthy();
});

test("columns come off and go on, and the last one cannot be removed", async () => {
  stubFetch({ [PROPOSAL]: PROPOSED_ANSWER });
  const { edited } = show();
  ask();
  await screen.findByTestId("query-proposal");
  fireEvent.click(chips("chips-columns").getByRole("button", { name: "Remove column Coupon" }));
  expect(chips("chips-columns").queryByText("Coupon")).toBeNull();
  const last = chips("chips-columns").getByRole("button", { name: "Remove column Issuer" }) as HTMLButtonElement;
  expect(last.disabled).toBe(true);
  fireEvent.change(screen.getByLabelText("Add column"), { target: { value: "maturity" } });
  expect(chips("chips-columns").getByText("Maturity")).toBeTruthy();
  expect(edited).toHaveBeenCalled();
});

test("a filter is edited in place: its operators are those of its column's type, and Apply changes the chip", async () => {
  stubFetch({ [PROPOSAL]: PROPOSED_ANSWER });
  show();
  ask();
  await screen.findByTestId("query-proposal");
  fireEvent.click(chips("chips-filters").getByRole("button", { name: "Edit filter Coupon > 4" }));
  const editor = within(screen.getByTestId("filter-editor"));
  const operators = Array.from((editor.getByLabelText("Filter operator") as HTMLSelectElement).options).map((o) => o.value);
  expect(operators).toEqual(["=", "!=", "<", "<=", ">", ">=", "between", "in", "is_null", "not_null"]);
  expect(editor.getByText(/never matches a comparison/)).toBeTruthy();
  fireEvent.change(editor.getByLabelText("Filter value"), { target: { value: "5.5" } });
  fireEvent.click(editor.getByRole("button", { name: "Apply filter" }));
  expect(screen.queryByTestId("filter-editor")).toBeNull();
  expect(chips("chips-filters").getByRole("button", { name: "Edit filter Coupon > 5.5" })).toBeTruthy();
});

test("a new filter on a text column offers its values, between takes two values, in takes a list, is missing takes none", async () => {
  stubFetch({});
  show();
  fireEvent.click(screen.getByRole("button", { name: "Build it myself" }));
  fireEvent.click(screen.getByRole("button", { name: "Add filter" }));
  let editor = within(screen.getByTestId("filter-editor"));
  fireEvent.change(editor.getByLabelText("Filter column"), { target: { value: "issuer" } });
  expect(Array.from((editor.getByLabelText("Filter operator") as HTMLSelectElement).options).map((o) => o.value)).toContain("contains");
  const suggestions = Array.from(document.querySelectorAll("datalist option")).map((o) => (o as HTMLOptionElement).value);
  expect(suggestions).toEqual(["Acme", "Globex", "Initech"]);
  fireEvent.change(editor.getByLabelText("Filter column"), { target: { value: "coupon_rate" } });
  fireEvent.change(editor.getByLabelText("Filter operator"), { target: { value: "between" } });
  expect(editor.getByLabelText("From")).toBeTruthy();
  expect(editor.getByLabelText("To")).toBeTruthy();
  fireEvent.change(editor.getByLabelText("Filter operator"), { target: { value: "in" } });
  expect(editor.getByLabelText("Filter values (one per line)")).toBeTruthy();
  fireEvent.change(editor.getByLabelText("Filter operator"), { target: { value: "is_null" } });
  expect(editor.queryByLabelText("Filter value")).toBeNull();
  fireEvent.click(editor.getByRole("button", { name: "Apply filter" }));
  expect(chips("chips-filters").getByRole("button", { name: "Edit filter Coupon is missing" })).toBeTruthy();
  fireEvent.click(chips("chips-filters").getByRole("button", { name: "Edit filter Coupon is missing" }));
  editor = within(screen.getByTestId("filter-editor"));
  fireEvent.click(editor.getByRole("button", { name: "Remove filter" }));
  expect(chips("chips-filters").queryByRole("button", { name: /Edit filter/ })).toBeNull();
});

test("a boolean column's value is a choice of true or false, and a filter with no value stays open and says so", () => {
  stubFetch({});
  show();
  fireEvent.click(screen.getByRole("button", { name: "Build it myself" }));
  fireEvent.click(screen.getByRole("button", { name: "Add filter" }));
  const editor = within(screen.getByTestId("filter-editor"));
  fireEvent.change(editor.getByLabelText("Filter column"), { target: { value: "callable" } });
  expect(Array.from((editor.getByLabelText("Filter value") as HTMLSelectElement).options).map((o) => o.value)).toEqual(["true", "false"]);
  fireEvent.change(editor.getByLabelText("Filter column"), { target: { value: "coupon_rate" } });
  fireEvent.click(editor.getByRole("button", { name: "Apply filter" }));
  expect(screen.getByTestId("filter-editor")).toBeTruthy();
  expect(editor.getByRole("alert").textContent).toContain("needs a value");
});

test("a sort is added and removed", () => {
  stubFetch({});
  show();
  fireEvent.click(screen.getByRole("button", { name: "Build it myself" }));
  fireEvent.change(screen.getByLabelText("Add sort column"), { target: { value: "coupon_rate" } });
  fireEvent.change(screen.getByLabelText("Add sort direction"), { target: { value: "desc" } });
  fireEvent.click(screen.getByRole("button", { name: "Add sort" }));
  expect(chips("chips-sort").getByText("Coupon, high to low")).toBeTruthy();
  fireEvent.click(chips("chips-sort").getByRole("button", { name: "Remove sort Coupon" }));
  expect(chips("chips-sort").queryByText("Coupon, high to low")).toBeNull();
});

test("Show result sends the spec as edited, with the proposal it came from, and hands the result on", async () => {
  const answer = queryResult();
  const stub = stubFetch({ [PROPOSAL]: PROPOSED_ANSWER, [RUN]: answer });
  const { ran } = show();
  ask();
  await screen.findByTestId("query-proposal");
  fireEvent.click(chips("chips-columns").getByRole("button", { name: "Remove column Coupon" }));
  fireEvent.click(screen.getByRole("button", { name: "Show result" }));
  await waitFor(() => expect(ran).toHaveLength(1));
  const sent = JSON.parse(String((stub.mock.calls.at(-1)![1] as RequestInit).body));
  expect(sent.spec.columns).toEqual(["issuer"]);
  expect(sent.spec.filters).toEqual(PROPOSED.filters);
  expect(sent.proposal_id).toBe(PROPOSED_ANSWER.proposal_id);
  expect(ran[0].result).toEqual(answer);
  expect(ran[0].proposalId).toBe(PROPOSED_ANSWER.proposal_id);
});

test("a hand-built query is run with no proposal", async () => {
  const stub = stubFetch({ [RUN]: queryResult() });
  const { ran } = show();
  fireEvent.click(screen.getByRole("button", { name: "Build it myself" }));
  fireEvent.click(screen.getByRole("button", { name: "Show result" }));
  await waitFor(() => expect(ran).toHaveLength(1));
  const sent = JSON.parse(String((stub.mock.calls.at(-1)![1] as RequestInit).body));
  expect(sent).toEqual({ spec: WHOLE });
});

test("a value the server refuses is said at its filter, and the other refusals at their place", async () => {
  stubFetch({
    [PROPOSAL]: PROPOSED_ANSWER,
    [RUN]: reply(422, { detail: { outcome: "bad_value", column: "coupon_rate", index: 0, value: "4", reason: "not a number" } }),
  });
  show();
  ask();
  await screen.findByTestId("query-proposal");
  fireEvent.click(screen.getByRole("button", { name: "Show result" }));
  const chip = await screen.findByRole("button", { name: "Edit filter Coupon > 4" });
  await waitFor(() => expect(chip.getAttribute("aria-invalid")).toBe("true"));
  expect(screen.getByRole("alert").textContent).toContain("not a number");
  expect(chip.getAttribute("aria-describedby")).toBeTruthy();
});

test("a column that left the product, a bad spec and no data are each said in words", async () => {
  const replies = [
    reply(422, { detail: { outcome: "unknown_column", column: "ghost", where: "columns", index: 1 } }),
    reply(422, { detail: { outcome: "bad_spec", reason: "at most 10 filters" } }),
    reply(404, { detail: { outcome: "no_released_data" } }),
  ];
  stubFetch({ [RUN]: () => replies.shift() });
  show();
  fireEvent.click(screen.getByRole("button", { name: "Build it myself" }));
  for (const sentence of ["Column ghost is not in this product any more.", "at most 10 filters",
                          "No data has been released for this product yet."]) {
    fireEvent.click(screen.getByRole("button", { name: "Show result" }));
    await waitFor(() => expect(screen.getAllByRole("alert").some((a) => a.textContent?.includes(sentence))).toBe(true));
  }
});

test("when the assistant is down the person is told so and can build the query themselves", async () => {
  stubFetch({ [PROPOSAL]: reply(503, { detail: "The model did not answer. Try again later.", reason: "timeout" }) });
  show();
  ask();
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("The query assistant is not available. You can build the query yourself.");
  await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Build it myself" })));
});

test("Start over rejects the proposal, empties the chips and keeps the request", async () => {
  const stub = stubFetch({ [PROPOSAL]: PROPOSED_ANSWER, [REJECT(PROPOSED_ANSWER.proposal_id)]: { outcome: "query_rejected" } });
  show();
  ask();
  await screen.findByTestId("query-proposal");
  fireEvent.click(screen.getByRole("button", { name: "Start over" }));
  await waitFor(() => expect(screen.queryByTestId("query-proposal")).toBeNull());
  expect(stub.mock.calls.map(([u]) => String(u))).toContain(`${CODE}/query/proposals/${PROPOSED_ANSWER.proposal_id}/reject`);
  expect((screen.getByLabelText("Describe the part you need") as HTMLTextAreaElement).value).toContain("coupon above 4");
});
