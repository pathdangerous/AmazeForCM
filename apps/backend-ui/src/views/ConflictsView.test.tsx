import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { User } from "../api";
import { renderWithTheme, Reply, stubFetch, USERS } from "../test/fixtures";
import ConflictsView from "./ConflictsView";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Phase 7.37b, T3: Masters -> Match conflicts. Each open conflict shows the record, what each identifier named and the load;
// the backend team decides Same as <internal ID> or New security, once. Every backend role reads.
const LIST = "/api/amaze/masters/conflicts";
const ID = "00000000-0000-4000-8000-0000000c0001";
const TEAM: User = { id: "dev-backend-team", display_name: "Blake Backend", email: "b@example.test", roles: ["backend_team"],
                     app: "backend" };
const STEWARD = USERS.find((u) => u.roles.includes("data_steward"))!;
const CONFLICT = {
  id: ID, created_at: "2026-12-04T08:00:00Z", load_id: "00000000-0000-4000-8000-00000000a003",
  feed_id: "00000000-0000-4000-8000-0000000000f1", row_number: 104, provider_id: "BBGXYZ123456",
  record: { ID_BB_GLOBAL: "BBGXYZ123456", ID_ISIN: "USY000001021", NAME: "BLUECREST SYSTEMS" },
  pointed: [{ step: "provider_id", identifiers: { ID_BB_GLOBAL: "BBGXYZ123456" }, internal_ids: [] },
            { step: "isin_mic", identifiers: { ID_ISIN: "USY000001021", ID_MIC_PRIM_EXCH: "XNYS" }, internal_ids: ["AMZ000001"] },
            { step: "sedol1", identifiers: { ID_SEDOL1: "B010372" }, internal_ids: ["AMZ000002"] }],
  options: [{ internal_id: "AMZ000001", name: "BLUECREST SYSTEMS" }, { internal_id: "AMZ000002", name: "KESTREL FOODS" }],
  new_allowed: true, decision: null,
};
const OPEN = { outcome: "conflicts_listed", open: 1, conflicts: [CONFLICT] };
const DECIDED = { outcome: "conflicts_listed", open: 0, conflicts: [{ ...CONFLICT, decision: {
  decision: "same_as", internal_id: "AMZ000001", decided_by: "dev-backend-team", at: "2026-12-04T09:00:00Z" } }] };

function show(me: User, extra = {}) {
  const stub = stubFetch({ [`GET ${LIST}?status=open`]: OPEN, [`GET ${LIST}?status=decided`]: DECIDED, ...extra });
  renderWithTheme(<ConflictsView devUser={me.id} me={me} people={{ "dev-backend-team": "Blake Backend" }} />);
  return stub;
}

test("an open conflict shows what each identifier named, and a steward reads it with no button", async () => {
  show(STEWARD);
  const card = await screen.findByTestId(`conflict-${ID}`);
  expect(card.textContent).toContain("BBGXYZ123456");
  const steps = within(card).getByTestId("conflict-pointed");
  expect(steps.textContent).toContain("ISIN and primary MIC");
  expect(steps.textContent).toContain("USY000001021");
  expect(within(steps).getByRole("link", { name: "AMZ000001" }).getAttribute("href")).toBe("#/masters/AMZ000001");
  expect(steps.textContent).toContain("SEDOL1");
  expect(steps.textContent).toContain("AMZ000002");
  expect(screen.getByTestId("conflicts-open").textContent).toBe("1 open conflict");
  expect(within(card).queryByRole("button")).toBeNull();
});

test("the backend team decides Same as one of the securities named", async () => {
  const stub = show(TEAM, { [`POST ${LIST}/${ID}/decision`]: { outcome: "conflict_decided", conflict_id: ID,
                                                                 decision: "same_as", internal_id: "AMZ000002", versions: 1 } });
  const card = await screen.findByTestId(`conflict-${ID}`);
  expect(within(card).getAllByRole("button").map((b) => b.textContent)).toEqual(
    ["Same as AMZ000001", "Same as AMZ000002", "New security"]);
  fireEvent.click(within(card).getByRole("button", { name: "Same as AMZ000002" }));
  expect((await screen.findByTestId("conflicts-note")).textContent).toBe("Decided: the record is AMZ000002.");
  const post = stub.mock.calls.find(([u, init]) => String(u) === `${LIST}/${ID}/decision` && init?.method === "POST")!;
  expect(JSON.parse(post[1]?.body as string)).toEqual({ decision: "same_as", internal_id: "AMZ000002" });
});

test("New security is not offered where the record's FIGI already is a security", async () => {
  stubFetch({ [`GET ${LIST}?status=open`]: { ...OPEN, conflicts: [{ ...CONFLICT, new_allowed: false }] } });
  renderWithTheme(<ConflictsView devUser={TEAM.id} me={TEAM} people={{}} />);
  const card = await screen.findByTestId(`conflict-${ID}`);
  expect(within(card).queryByRole("button", { name: "New security" })).toBeNull();
});

test("a refusal is shown in the server's words, and a decided conflict shows who decided", async () => {
  show(TEAM, { [`POST ${LIST}/${ID}/decision`]: new Reply(409, { detail: "This conflict is already decided." }) });
  fireEvent.click(within(await screen.findByTestId(`conflict-${ID}`)).getByRole("button", { name: "New security" }));
  expect((await screen.findByTestId("conflicts-error")).textContent).toBe("Not now: This conflict is already decided.");
  fireEvent.click(screen.getByRole("radio", { name: "Decided" }));
  const decided = await screen.findByTestId(`conflict-${ID}`);
  expect(within(decided).getByTestId("conflict-decision").textContent).toContain("Same as AMZ000001");
  expect(within(decided).getByTestId("conflict-decision").textContent).toContain("Blake Backend");
});
