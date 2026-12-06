import { cleanup, fireEvent, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { User } from "../api";
import { FEED_ID, renderWithTheme, stubFetch, USERS } from "../test/fixtures";
import FilePatternPanel from "./FilePatternPanel";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Phase 7.35: the drop folder's file-name pattern in the feed page's Schedule section, and the files it ignores (T3).
const URL = `/api/amaze/feeds/${FEED_ID}/file-pattern`;
const TEAM: User = { id: "dev-backend-team", display_name: "Blake Backend", email: "b@example.test", roles: ["backend_team"],
                     app: "backend" };
const STEWARD = USERS.find((u) => u.roles.includes("data_steward"))!;
const BBG = "BBG security master {dd}-{MM}-{yyyy}.csv";
const VERSION = { id: "p1", feed_id: FEED_ID, version: 1, created_at: "2026-12-05T08:00:00Z", decided_by: "dev-backend-team",
                  pattern: BBG };
const SHOWN = { outcome: "file_pattern_shown", feed_id: FEED_ID, current: VERSION, versions: [VERSION],
                not_matching: ["notes.txt", "readme.csv"] };
const NONE = { ...SHOWN, current: null, versions: [], not_matching: [] };

function show(answer: unknown, me: User = TEAM, extra = {}) {
  const stub = stubFetch({ [`GET ${URL}`]: answer, ...extra });
  renderWithTheme(<FilePatternPanel feedId={FEED_ID} me={me} devUser={me.id} />);
  return stub;
}

test("the pattern in force and the files that do not match it are shown, with no action", async () => {
  show(SHOWN, STEWARD);
  expect((await screen.findByTestId("pattern-current")).textContent).toBe(`File name pattern: ${BBG}`);
  const ignored = screen.getByTestId("pattern-not-matching");
  expect(ignored.textContent).toBe("Not matching the pattern: notes.txt, readme.csv");
  expect(ignored.querySelector("button")).toBeNull();
  expect(ignored.textContent).not.toContain("!");
  expect(screen.queryByTestId("pattern-change")).toBeNull(); // a steward reads it only
});

test("no pattern says the newest file is taken and lists nothing", async () => {
  show(NONE);
  expect((await screen.findByTestId("pattern-current")).textContent)
    .toBe("File name pattern: none (the newest file in the drop folder is taken)");
  expect(screen.queryByTestId("pattern-not-matching")).toBeNull();
});

test("the backend team saves a pattern as a new version", async () => {
  const stub = show(NONE, TEAM, { [`POST ${URL}`]: { outcome: "file_pattern_saved", version: VERSION } });
  fireEvent.click(await screen.findByTestId("pattern-change"));
  fireEvent.change(screen.getByTestId("pattern-input"), { target: { value: BBG } });
  fireEvent.click(screen.getByTestId("pattern-save"));
  expect((await screen.findByTestId("pattern-note")).textContent).toBe("Saved as version 1.");
  const post = stub.mock.calls.find(([u, init]) => String(u) === URL && init?.method === "POST")!;
  expect(JSON.parse(post[1]?.body as string)).toEqual({ pattern: BBG });
});
