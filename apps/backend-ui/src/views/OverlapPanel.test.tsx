import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { OverlapAnswer } from "../api";
import { inspected, renderWithTheme, stubFetch, UPLOAD_ID, UPLOAD_PATH, USERS } from "../test/fixtures";
import OverlapPanel from "./OverlapPanel";
import UploadView from "./UploadView";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const OVERLAP = `POST /api/amaze/uploads/${UPLOAD_ID}/overlap`;
const CONFIRM = `POST /api/amaze/uploads/${UPLOAD_ID}/confirm`;
const TEAM = USERS[0];
const found = (over: Partial<Extract<OverlapAnswer, { outcome: "overlap_found" }>> = {}): OverlapAnswer => ({
  outcome: "overlap_found", same_file: [], feeds: [{
    feed_id: "f1", feed_code: "bbg_security_master", feed_name: "Bloomberg security master", product_code: "bbg_security_master",
    product_name: "Bloomberg security master", percent: 82, matched_count: 9, column_count: 11,
    matched: [{ column: "TICKER", element_key: "instrument_id", element_name: "Instrument ID" }] }], ...over });

function show(answer: unknown, onAnswer = vi.fn(), onContinue = vi.fn()) {
  const fetchStub = stubFetch({ [OVERLAP]: answer });
  renderWithTheme(<OverlapPanel uploadId={UPLOAD_ID} filename="Security Master 2026.xlsx" sheet="Master" headerRow={1}
                                devUser="dev-operator" onAnswer={onAnswer} onContinue={onContinue} />);
  return { fetchStub, onAnswer, onContinue };
}

test("it says how much of the file an existing feed already loads, and names the feed and its product", async () => {
  const { fetchStub, onAnswer } = show(found());
  const panel = await screen.findByTestId("overlap-panel");
  expect(panel.textContent).toContain("82% of these columns are already loaded by bbg_security_master, product: Bloomberg security master");
  expect(panel.textContent).toContain("TICKER → Instrument ID");
  const [, init] = fetchStub.mock.calls[0];
  expect(JSON.parse(String(init?.body))).toEqual({ filename: "Security Master 2026.xlsx", sheet: "Master", header_row: 1 });
  await waitFor(() => expect(onAnswer).toHaveBeenLastCalledWith(expect.objectContaining({ outcome: "overlap_found" })));
});

test("the two choices: open the existing product, or continue onboarding", async () => {
  const { onContinue } = show(found());
  const open = await screen.findByRole("link", { name: "Open the existing product" });
  expect(open.getAttribute("href")).toBe("#/feed/f1");
  fireEvent.click(screen.getByRole("button", { name: "Continue onboarding" }));
  expect(onContinue).toHaveBeenCalledTimes(1);
  expect(screen.getByTestId("overlap-continuing").textContent).toContain("recorded on the onboarding timeline");
});

test("a feed that has no product yet is named without one, and the link still opens the feed", async () => {
  show(found({ feeds: [{ ...(found() as Extract<OverlapAnswer, { outcome: "overlap_found" }>).feeds[0], product_code: null, product_name: null }] }));
  const panel = await screen.findByTestId("overlap-panel");
  expect(panel.textContent).toContain("already loaded by bbg_security_master (no product yet)");
});

test("the same file already received is said with the feed and the date", async () => {
  show(found({ feeds: [], same_file: [{ feed_id: "f2", feed_code: "bbg_old", received_at: "2026-11-20T07:30:00Z" }] }));
  const same = await screen.findByTestId("overlap-same-file");
  expect(same.textContent).toContain("This exact file was already received by bbg_old");
});

test("nothing in common shows nothing", async () => {
  const { fetchStub, onAnswer } = show({ outcome: "no_overlap" });
  await waitFor(() => expect(onAnswer).toHaveBeenCalledWith(expect.objectContaining({ outcome: "no_overlap" })));
  expect(screen.queryByTestId("overlap-panel")).toBeNull();
  expect(fetchStub).toHaveBeenCalledTimes(1);
});

test("a check that fails never blocks: it says so in a line and offers nothing to answer", async () => {
  const { onAnswer } = show(undefined);
  await waitFor(() => expect(screen.getByTestId("overlap-failed").textContent).toContain("could not be checked"));
  expect(onAnswer).toHaveBeenLastCalledWith(null);
  expect(screen.queryByRole("alert")).toBeNull();
});

// ---------------------------------------------------------------- on the upload screen

async function uploaded(overlap: unknown) {
  const fetchStub = stubFetch({
    [`POST ${UPLOAD_PATH}`]: inspected(), [OVERLAP]: overlap,
    [CONFIRM]: { outcome: "uploaded", feed_id: "new", feed_code: "x", fetch_id: "y", row_count: 3, columns: [], onboarding_id: "o1" } });
  renderWithTheme(<UploadView me={TEAM} onUploaded={vi.fn()} />);
  fireEvent.change(screen.getByLabelText("File to onboard"), { target: { files: [new File(["x"], "Security Master 2026.xlsx")] } });
  fireEvent.click(screen.getByTestId("upload-send"));
  await screen.findByTestId("upload-summary");
  fireEvent.click(screen.getByTestId("upload-schedule-kind-one_time"));
  return fetchStub;
}

const confirmBody = (fetchStub: ReturnType<typeof stubFetch>) => {
  const call = fetchStub.mock.calls.find(([u]) => String(u).endsWith("/confirm"));
  return call ? JSON.parse(String(call[1]?.body)) : undefined;
};

test("on the upload screen the panel sits above Create the feed, which is never disabled by it", async () => {
  const fetchStub = await uploaded(found());
  await screen.findByTestId("overlap-panel");
  await waitFor(() => expect((screen.getByTestId("upload-confirm") as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(screen.getByTestId("upload-confirm"));
  await waitFor(() => expect(confirmBody(fetchStub)).toBeDefined());
  expect(confirmBody(fetchStub).overlap).toEqual({ choice: "continue", feeds: ["bbg_security_master"], percent: 82, same_file: [] });
});

test("a file nothing loads yet sends no overlap choice", async () => {
  const fetchStub = await uploaded({ outcome: "no_overlap" });
  await waitFor(() => expect((screen.getByTestId("upload-confirm") as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(screen.getByTestId("upload-confirm"));
  await waitFor(() => expect(confirmBody(fetchStub)).toBeDefined());
  expect(confirmBody(fetchStub).overlap).toBeUndefined();
});

test("the same file alone is also written to the timeline when the feed is created", async () => {
  const fetchStub = await uploaded(found({ feeds: [], same_file: [{ feed_id: "f2", feed_code: "bbg_old", received_at: null }] }));
  await screen.findByTestId("overlap-same-file");
  await waitFor(() => expect((screen.getByTestId("upload-confirm") as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(screen.getByTestId("upload-confirm"));
  await waitFor(() => expect(confirmBody(fetchStub)).toBeDefined());
  expect(confirmBody(fetchStub).overlap).toEqual({ choice: "continue", feeds: [], percent: null, same_file: ["bbg_old"] });
});
