import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, expect, test, vi } from "vitest";
import type { ImpactChange, ImpactItem } from "../api";
import { FEED_ID, Reply, renderWithTheme, stubFetch } from "../test/fixtures";
import ImpactPanel from "./ImpactPanel";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const ROUTE = "POST /api/amaze/impact";
const CHANGE: ImpactChange = { kind: "column_type_changed", column: "BEST_DPS", was: "DOUBLE", now: "VARCHAR" };
const item = (over: Partial<ImpactItem> = {}): ImpactItem => ({
  change_kind: "column_type_changed", summary: "BEST_DPS changes type from DOUBLE to VARCHAR.", feed_code: "syn_security_master",
  product_code: "syn_security_master", product_name: "Security master", severity: "breaking",
  columns: [{ element_key: "dividend_per_share", name: "Dividend per share", source_column: "BEST_DPS", severity: "breaking",
              effect: "its type changes from DOUBLE to VARCHAR" }],
  consumers: { count: 2, user_ids: ["dev-requester", "dev-operator"], names: ["Riley Requester", "Olive Operator"] }, ...over });
const found = (severity: "breaking" | "changed" | "informational", over: Partial<ImpactItem> = {}) =>
  ({ outcome: "impact_found", severity, items: [item({ severity, ...over })] });

function show(answer: unknown, gate = vi.fn()) {
  const fetchStub = stubFetch({ [ROUTE]: answer });
  renderWithTheme(<ImpactPanel feedId={FEED_ID} changes={[CHANGE]} devUser="dev-operator" onGate={gate} />);
  return { gate, fetchStub };
}

test("a breaking impact names the product, the column, the consumers, and holds the gate until the tick", async () => {
  const { gate } = show(found("breaking"));
  const panel = await screen.findByTestId("impact-panel");
  expect(panel.getAttribute("data-severity")).toBe("breaking");
  expect(panel.textContent).toContain("Security master");
  expect(panel.textContent).toContain("BEST_DPS");
  expect(panel.textContent).toContain("2 consumers: Riley Requester, Olive Operator.");
  expect(panel.textContent).toContain("Breaking"); // the word, not only the colour
  await waitFor(() => expect(gate).toHaveBeenLastCalledWith(true));
  fireEvent.click(screen.getByTestId("impact-seen"));
  await waitFor(() => expect(gate).toHaveBeenLastCalledWith(false));
});

test("the gate is closed while the impact is being read, so the tick cannot be skipped", async () => {
  const { gate } = show(found("breaking"));
  expect(screen.getByTestId("impact-loading")).toBeTruthy();
  expect(gate).toHaveBeenCalledWith(true);
  await screen.findByTestId("impact-panel");
});

test.each(["changed", "informational"] as const)("a %s impact is shown and needs no tick", async (severity) => {
  const { gate } = show(found(severity));
  const panel = await screen.findByTestId("impact-panel");
  expect(panel.getAttribute("data-severity")).toBe(severity);
  expect(screen.queryByTestId("impact-seen")).toBeNull();
  await waitFor(() => expect(gate).toHaveBeenLastCalledWith(false));
});

test("a product nobody consumes says so", async () => {
  show(found("changed", { consumers: { count: 0, user_ids: [], names: [] } }));
  expect((await screen.findByTestId("impact-consumers")).textContent).toBe("No consumer has asked for this data yet.");
});

test("no impact is one line and opens the gate", async () => {
  const { gate } = show({ outcome: "no_impact", reason: "syn_x has no product yet, so nobody consumes it." });
  expect((await screen.findByTestId("impact-none")).textContent).toBe("No impact: syn_x has no product yet, so nobody consumes it.");
  await waitFor(() => expect(gate).toHaveBeenLastCalledWith(false));
});

test("an impact that cannot be read is said in words and does not hold the approval", async () => {
  const { gate } = show(new Reply(503, { detail: "down" }));
  expect((await screen.findByTestId("impact-failed")).textContent).toContain("The impact could not be read");
  await waitFor(() => expect(gate).toHaveBeenLastCalledWith(false));
});

function Host({ gate }: { gate: (blocked: boolean) => void }) {
  const [now, setNow] = useState("VARCHAR");
  return <><button onClick={() => setNow("TEXT")}>change it</button>
    <ImpactPanel feedId={FEED_ID} changes={[{ ...CHANGE, now } as ImpactChange]} devUser="dev-operator" onGate={gate} /></>;
}

test("a changed change is read again and the tick starts unticked", async () => {
  const fetchStub = stubFetch({ [ROUTE]: found("breaking") });
  renderWithTheme(<Host gate={vi.fn()} />);
  fireEvent.click(await screen.findByTestId("impact-seen"));
  expect((screen.getByTestId("impact-seen") as HTMLInputElement).checked).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "change it" }));
  await waitFor(() => expect(fetchStub).toHaveBeenCalledTimes(2));
  expect(((await screen.findByTestId("impact-seen")) as HTMLInputElement).checked).toBe(false);
});
