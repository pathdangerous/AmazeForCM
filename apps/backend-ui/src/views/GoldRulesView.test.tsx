import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { User } from "../api";
import { renderWithTheme, Reply, stubFetch, USERS } from "../test/fixtures";
import GoldRulesView from "./GoldRulesView";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Phase 7.37c, T5: Masters -> Gold copy rules. Who wins over whom, on what field: a default provider order and per-element
// overrides, each saved as a new version by the backend team; every backend role reads them and every version.
const URL = "/api/amaze/masters/gold-rules";
const TEAM = USERS.find((u) => u.roles.includes("backend_team"))!;
const STEWARD: User = USERS.find((u) => u.roles.includes("data_steward"))!;
const V1 = { version: 1, default_order: ["bloomberg", "refinitiv"], decided_by: "seed", created_at: "2026-12-07T08:00:00Z",
             overrides: { eqy_sh_out: ["refinitiv", "bloomberg"], eqy_free_float_pct: ["refinitiv", "bloomberg"] } };
const SHOWN = { outcome: "gold_rules_shown", current: V1, versions: [V1], providers: ["bloomberg", "refinitiv"] };

function show(me: User, extra = {}) {
  const stub = stubFetch({ [`GET ${URL}`]: SHOWN, ...extra });
  renderWithTheme(<GoldRulesView devUser={me.id} me={me} />);
  return stub;
}

function posted(stub: ReturnType<typeof stubFetch>) {
  const post = stub.mock.calls.find(([u, init]) => String(u) === URL && init?.method === "POST")!;
  return JSON.parse(post[1]?.body as string);
}

test("a steward reads the rules in force and every version, with no button", async () => {
  show(STEWARD);
  expect((await screen.findByTestId("gold-rules-current")).textContent).toContain("Version 1");
  expect(screen.getByTestId("gold-rules-default").textContent).toBe("Bloomberg, then Refinitiv");
  const shares = screen.getByTestId("gold-rule-eqy_sh_out");
  expect(shares.textContent).toContain("Refinitiv, then Bloomberg");
  expect(screen.getByTestId("gold-rules-versions").textContent).toContain("Version 1");
  expect(screen.queryByTestId("gold-rules-save")).toBeNull();
  expect(screen.queryByTestId("gold-rules-edit")).toBeNull();
});

test("the backend team puts Bloomberg first for shares outstanding and saves the next version", async () => {
  const v2 = { ...V1, version: 2, decided_by: "dev-backend-team",
               overrides: { ...V1.overrides, eqy_sh_out: ["bloomberg", "refinitiv"] } };
  const stub = show(TEAM, { [`POST ${URL}`]: { outcome: "gold_rules_saved", version: v2, gold: 30 } });
  fireEvent.click(await screen.findByTestId("gold-rules-edit"));
  const row = screen.getByTestId("gold-override-eqy_sh_out");
  fireEvent.change(within(row).getByTestId("gold-order-1"), { target: { value: "bloomberg" } });
  fireEvent.change(within(row).getByTestId("gold-order-2"), { target: { value: "refinitiv" } });
  fireEvent.click(screen.getByTestId("gold-rules-save"));
  expect((await screen.findByTestId("gold-rules-note")).textContent).toBe("Saved as version 2: 30 gold values changed.");
  expect(posted(stub)).toEqual({ default_order: ["bloomberg", "refinitiv"],
                                 overrides: { eqy_sh_out: ["bloomberg", "refinitiv"],
                                              eqy_free_float_pct: ["refinitiv", "bloomberg"] } });
});

test("an override for a new element is added, and a refusal is shown in the server's words", async () => {
  const detail = "no_such is not a glossary element.";
  const stub = show(TEAM, { [`POST ${URL}`]: new Reply(422, { detail }) });
  fireEvent.click(await screen.findByTestId("gold-rules-edit"));
  fireEvent.change(screen.getByTestId("gold-new-element"), { target: { value: "no_such" } });
  fireEvent.click(screen.getByTestId("gold-override-add"));
  const row = screen.getByTestId("gold-override-no_such");
  fireEvent.change(within(row).getByTestId("gold-order-2"), { target: { value: "" } });  // Bloomberg only
  fireEvent.click(screen.getByTestId("gold-rules-save"));
  expect((await screen.findByTestId("gold-rules-error")).textContent).toContain(detail);
  expect(posted(stub).overrides.no_such).toEqual(["bloomberg"]);
});

test("an override can be removed", async () => {
  const stub = show(TEAM, { [`POST ${URL}`]: { outcome: "gold_rules_unchanged", current: V1 } });
  fireEvent.click(await screen.findByTestId("gold-rules-edit"));
  fireEvent.click(within(screen.getByTestId("gold-override-eqy_free_float_pct")).getByTestId("gold-override-remove"));
  fireEvent.click(screen.getByTestId("gold-rules-save"));
  expect((await screen.findByTestId("gold-rules-note")).textContent).toBe("Nothing changed.");
  expect(Object.keys(posted(stub).overrides)).toEqual(["eqy_sh_out"]);
});
