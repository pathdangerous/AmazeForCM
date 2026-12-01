import { expect, test } from "vitest";
import { formatUtc, freshnessLine } from "./format";

test("a time is shown in UTC whatever the browser's zone, as the date and the minute", () => {
  expect(formatUtc("2026-12-01T07:12:45+00:00")).toBe("2026-12-01 07:12 UTC");
  expect(formatUtc("2026-12-01T12:42:00+05:30")).toBe("2026-12-01 07:12 UTC");
  expect(formatUtc("2026-12-01T23:59:59Z")).toBe("2026-12-01 23:59 UTC");
});

test("a time with no zone is read as UTC, never as the browser's own", () => {
  expect(formatUtc("2026-11-18T12:44:00")).toBe("2026-11-18 12:44 UTC");
  expect(formatUtc("2026-11-18T12:44:00.123456")).toBe("2026-11-18 12:44 UTC");
});

test("something that is not a time is shown as it is", () => {
  expect(formatUtc("soon")).toBe("soon");
});

test("the freshness line says how often the product is updated and when it was last released", () => {
  expect(freshnessLine("Updated daily", "2026-12-01T07:12:00Z")).toBe("Updated daily, last released 2026-12-01 07:12 UTC");
  expect(freshnessLine("One-time load", "2026-12-01T07:12:00Z")).toBe("One-time load, released 2026-12-01 07:12 UTC");
  expect(freshnessLine(null, "2026-12-01T07:12:00Z")).toBe("Last released 2026-12-01 07:12 UTC");
  expect(freshnessLine("Updated daily", null)).toBe("Not released yet");
});
