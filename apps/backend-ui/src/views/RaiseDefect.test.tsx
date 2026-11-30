import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { Reply, renderWithTheme, stubFetch } from "../test/fixtures";
import RaiseDefect from "./RaiseDefect";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Phase 7.25, T2: the Raise defect button and its dialog. A stubbed API; no model is called.
const RAISE = "POST /api/amaze/defects";
const DEFECT = {
  id: "d1", number: "DEF-0007", title: "BEST_SALES is flagged", source_kind: "exception_group", source_ref: "f1|r|9.9", feed_id: "f1",
  feed_code: "BEST_SEC", product_id: null, product_code: null, rule_key: "r", element_key: null, owner: "dev-data-owner",
  created_by: "dev-backend-team", created_at: "2026-11-30T09:00:00Z", status: "open", assignee: null, severity: "medium",
  updated_at: "2026-11-30T09:00:00Z", closed_at: null,
};
const SOURCE = { kind: "exception_group" as const, ref: "f1|r|9.9", title: "r flags 2 rows of BEST_SEC", description: "Pattern 9.9." };
const body = (stub: ReturnType<typeof stubFetch>) => JSON.parse(String(stub.mock.calls.find(([u]) => String(u) === "/api/amaze/defects")![1]!.body));

function show(answer: unknown) {
  const stub = stubFetch({ [RAISE]: answer });
  renderWithTheme(<RaiseDefect source={SOURCE} devUser="dev-backend-team" />);
  return stub;
}

test("the dialog is closed until the button is pressed, and holds the suggested title and description", () => {
  show({});
  expect(screen.queryByRole("dialog")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Raise defect" }));
  expect(screen.getByRole("dialog", { name: "Raise defect" })).toBeTruthy();
  expect((screen.getByLabelText(/Title/) as HTMLInputElement).value).toBe("r flags 2 rows of BEST_SEC");
  expect((screen.getByLabelText("What is wrong") as HTMLTextAreaElement).value).toBe("Pattern 9.9.");
  expect((screen.getByLabelText("Severity") as HTMLSelectElement).value).toBe("");
});

test("Raise is disabled while the title is blank", () => {
  show({});
  fireEvent.click(screen.getByRole("button", { name: "Raise defect" }));
  fireEvent.change(screen.getByLabelText(/Title/), { target: { value: "   " } });
  expect((screen.getByRole("button", { name: "Raise" }) as HTMLButtonElement).disabled).toBe(true);
});

test("raising posts the source, the person's words and no severity by default, then names the number with a link", async () => {
  const onRaised = vi.fn();
  const stub = stubFetch({ [RAISE]: { outcome: "raised", defect: DEFECT, told: ["dev-data-owner"] } });
  renderWithTheme(<RaiseDefect source={SOURCE} devUser="dev-backend-team" onRaised={onRaised} />);
  fireEvent.click(screen.getByRole("button", { name: "Raise defect" }));
  fireEvent.change(screen.getByLabelText(/Title/), { target: { value: "  BEST_SALES is flagged  " } });
  fireEvent.click(screen.getByRole("button", { name: "Raise" }));
  const done = await screen.findByRole("status");
  expect(done.textContent).toContain("Raised DEF-0007 (medium). One person was told.");
  expect((done.querySelector("a") as HTMLAnchorElement).getAttribute("href")).toBe("#/defects/d1");
  expect(body(stub)).toEqual({ source_kind: "exception_group", source_ref: "f1|r|9.9", title: "BEST_SALES is flagged",
                               description: "Pattern 9.9.", severity: null });
  expect(onRaised).toHaveBeenCalledWith(DEFECT);
  expect(screen.queryByRole("button", { name: "Raise" })).toBeNull(); // done: only Close is left
});

test("a chosen severity is sent", async () => {
  const stub = show({ outcome: "raised", defect: { ...DEFECT, severity: "critical" }, told: [] });
  fireEvent.click(screen.getByRole("button", { name: "Raise defect" }));
  fireEvent.change(screen.getByLabelText("Severity"), { target: { value: "critical" } });
  fireEvent.click(screen.getByRole("button", { name: "Raise" }));
  await screen.findByText(/Raised/);
  expect(body(stub).severity).toBe("critical");
});

test("a source that already has an open defect names it and says the occurrence was linked", async () => {
  show({ outcome: "already_open", defect_id: "d9", number: "DEF-0003", status: "in_progress" });
  fireEvent.click(screen.getByRole("button", { name: "Raise defect" }));
  fireEvent.click(screen.getByRole("button", { name: "Raise" }));
  const note = await screen.findByRole("status");
  expect(note.textContent).toContain("DEF-0003 is already open for this source (in progress)");
  expect((note.querySelector("a") as HTMLAnchorElement).getAttribute("href")).toBe("#/defects/d9");
});

test("a source the data no longer holds shows the reason and keeps the dialog open to try again", async () => {
  show({ outcome: "source_not_found", reason: "No held load of this feed has an exception group for that rule now." });
  fireEvent.click(screen.getByRole("button", { name: "Raise defect" }));
  fireEvent.click(screen.getByRole("button", { name: "Raise" }));
  expect((await screen.findByRole("alert")).textContent).toContain("No held load of this feed");
  expect(screen.getByRole("button", { name: "Raise" })).toBeTruthy();
});

test("a refusal by the API is shown in words", async () => {
  show(new Reply(422, { detail: "A defect needs a title" }));
  fireEvent.click(screen.getByRole("button", { name: "Raise defect" }));
  fireEvent.click(screen.getByRole("button", { name: "Raise" }));
  await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("Not accepted: A defect needs a title"));
});

const DRAFT = "POST /api/amaze/defects/draft";

test("Draft with the agent fills the title and description for the person to edit, and raises nothing", async () => {
  const stub = stubFetch({ [DRAFT]: { outcome: "draft_ready", title: "Drafted title", description: "Drafted description.", log_id: "log1" } });
  renderWithTheme(<RaiseDefect source={SOURCE} devUser="dev-backend-team" />);
  fireEvent.click(screen.getByRole("button", { name: "Raise defect" }));
  fireEvent.click(screen.getByRole("button", { name: "Draft with the agent" }));
  await waitFor(() => expect((screen.getByLabelText(/Title/) as HTMLInputElement).value).toBe("Drafted title"));
  expect((screen.getByLabelText("What is wrong") as HTMLTextAreaElement).value).toBe("Drafted description.");
  expect(screen.getByTestId("draft-note").textContent).toContain("the agent raises nothing");
  const calls = stub.mock.calls.map(([u]) => String(u));
  expect(calls).toEqual(["/api/amaze/defects/draft"]); // no raise
  expect(JSON.parse(String(stub.mock.calls[0][1]!.body))).toEqual({ source_kind: "exception_group", source_ref: "f1|r|9.9" });
  fireEvent.change(screen.getByLabelText(/Title/), { target: { value: "My own title" } }); // the person edits it
  expect((screen.getByLabelText(/Title/) as HTMLInputElement).value).toBe("My own title");
});

test("a draft the data cannot back says why and leaves the person's words alone", async () => {
  stubFetch({ [DRAFT]: { outcome: "source_not_found", reason: "No held load of this feed has that group now." } });
  renderWithTheme(<RaiseDefect source={SOURCE} devUser="dev-backend-team" />);
  fireEvent.click(screen.getByRole("button", { name: "Raise defect" }));
  fireEvent.click(screen.getByRole("button", { name: "Draft with the agent" }));
  expect((await screen.findByRole("alert")).textContent).toContain("No held load of this feed");
  expect((screen.getByLabelText(/Title/) as HTMLInputElement).value).toBe("r flags 2 rows of BEST_SEC");
});

test("a manual defect has no Draft button: there is no evidence to draft from", () => {
  renderWithTheme(<RaiseDefect source={{ kind: "manual", ref: null, title: "" }} devUser="dev-backend-team" />);
  fireEvent.click(screen.getByRole("button", { name: "Raise defect" }));
  expect(screen.queryByRole("button", { name: "Draft with the agent" })).toBeNull();
});

test("a defect of the person's own names its feed, rule and element, and sends no ref", async () => {
  const stub = stubFetch({ [RAISE]: { outcome: "raised", defect: { ...DEFECT, source_kind: "manual" }, told: [] } });
  renderWithTheme(<RaiseDefect label="New defect" source={{ kind: "manual", ref: null, title: "" }} devUser="dev-backend-team" />);
  fireEvent.click(screen.getByRole("button", { name: "New defect" }));
  fireEvent.change(screen.getByLabelText(/Title/), { target: { value: "Prices are stale" } });
  fireEvent.change(screen.getByLabelText(/Feed \(code or id/), { target: { value: " BEST_SEC " } });
  fireEvent.change(screen.getByLabelText(/Rule key/), { target: { value: "px_present" } });
  fireEvent.click(screen.getByRole("button", { name: "Raise" }));
  await screen.findByText(/Raised/);
  expect(body(stub)).toEqual({ source_kind: "manual", source_ref: null, title: "Prices are stale", description: "", severity: null,
                               feed: "BEST_SEC", rule_key: "px_present", element_key: null });
});

test("a defect from a source shows no feed, rule or element fields", () => {
  show({});
  fireEvent.click(screen.getByRole("button", { name: "Raise defect" }));
  expect(screen.queryByLabelText(/Feed \(code or id/)).toBeNull();
});

test("Cancel closes the dialog and a second opening starts from the suggestion again", () => {
  show({});
  fireEvent.click(screen.getByRole("button", { name: "Raise defect" }));
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("dialog")).toBeNull();
});
