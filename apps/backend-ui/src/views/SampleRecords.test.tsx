import { cleanup, fireEvent, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { FEED_ID, renderWithTheme, stubFetch } from "../test/fixtures";
import SampleRecords from "./SampleRecords";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const URL = `GET /api/amaze/feeds/${FEED_ID}/mapping-samples?column=traded_qty&n=2`;

test("Show 2 sample records shows each row with its number, the raw value and the other mapped columns", async () => {
  stubFetch({ [URL]: { outcome: "samples_shown", column: "traded_qty", row_count: 70, samples: [
    { row: 12, value: " 1000", others: [{ column: "instr_id", value: "syn-0012" }] },
    { row: 55, value: null, others: [] }] } });
  renderWithTheme(<SampleRecords feedId={FEED_ID} column="traded_qty" devUser="dev-operator" />);
  fireEvent.click(screen.getByRole("link", { name: "Show 2 sample records" }));
  const shown = (await screen.findByTestId("samples")).textContent ?? "";
  expect(shown).toContain("row 12 of 70");
  expect(shown).toContain("row 55 of 70");
  expect(shown).toContain("1000");
  expect(shown).toContain("instr_id");
  expect(shown).toContain("syn-0012");
  expect(shown).toContain("(empty)");
});

test("a typed refusal is shown in words", async () => {
  stubFetch({ [URL]: { outcome: "no_file", reason: "The feed has no fetched file yet." } });
  renderWithTheme(<SampleRecords feedId={FEED_ID} column="traded_qty" devUser="dev-operator" />);
  fireEvent.click(screen.getByRole("link", { name: "Show 2 sample records" }));
  expect((await screen.findByTestId("samples")).textContent).toContain("The feed has no fetched file yet.");
});
