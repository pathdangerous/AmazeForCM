import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { FEED_ID, renderWithTheme, stubFetch } from "../test/fixtures";
import { formatWhen } from "../theme";
import MastersView from "./MastersView";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Phase 7.37a, T4: Masters -> Security master. A list with search, and one security's detail by Bhupen's sections (A as the
// cross-reference, then B, C, D, E, J), each field with its value, the load it came from and its history. Read only.
const LIST = "/api/amaze/masters/securities";
const L1 = "00000000-0000-4000-8000-00000000a001";
const L2 = "00000000-0000-4000-8000-00000000a002";
const ROW = { internal_id: "AMZ000001", provider: "bloomberg", provider_id: "BBG0000C0DE1", name: "NORTHWIND HOLDINGS",
              ticker: "QWER", isin: "US0000000001", security_type: "Common Stock", country: "US", in_latest_load: true };
const GONE = { ...ROW, internal_id: "AMZ000002", provider_id: "BBG0000C0DE2", name: "KESTREL FOODS", ticker: "ZXCV",
               in_latest_load: false };
const LISTED = { outcome: "securities_listed", total: 2, securities: [ROW, GONE] };
const ONE = (value: unknown, load = L1, version = 1) => ({ version, load_id: load, value });
const DETAIL = {
  outcome: "security_shown", internal_id: "AMZ000001", provider: "bloomberg", provider_id: "BBG0000C0DE1", feed_id: FEED_ID,
  feed_code: "syn_bbg_security_master", first_load_id: L1, in_latest_load: true,
  sections: [
    { section: "A", title: "Security identification fields", table: "security_xref", fields: [
      { mnemonic: "ID_BB_GLOBAL", description: "Bloomberg Global Identifier (FIGI)", value: "BBG0000C0DE1", load_id: L1,
        history: [ONE("BBG0000C0DE1")] },
      { mnemonic: "ID_ISIN", description: "International Securities Identification Number", value: "US0000000001",
        load_id: L1, history: [ONE("US0000000001")] }] },
    { section: "B", title: "Security name and descriptive fields", table: "security_master", fields: [
      { mnemonic: "NAME", description: "Short security name", value: "NORTHWIND HOLDINGS GROUP", load_id: L2,
        history: [ONE("NORTHWIND HOLDINGS"), ONE("NORTHWIND HOLDINGS GROUP", L2, 2)] },
      { mnemonic: "TICKER", description: "Trading ticker symbol", value: "QWER", load_id: L1, history: [ONE("QWER")] }] },
    { section: "C", title: "Geographic and exchange fields", table: "security_master", fields: [] },
    { section: "D", title: "Industry and classification fields", table: "security_master", fields: [] },
    { section: "E", title: "Equity-specific fields", table: "security_equity", fields: [
      { mnemonic: "MARKET_CAP", description: "Market capitalization", value: 1080.5, load_id: L2,
        history: [ONE(1000.46), ONE(1080.5, L2, 2)] }] },
    { section: "J", title: "Additional issuer and company reference fields", table: "security_issuer", fields: [] }],
  events: [],
  loads: [{ id: L1, received_at: "2026-12-02T08:00:00Z" }, { id: L2, received_at: "2026-12-03T08:00:00Z" }],
};

test("the list shows each security, whether it is in the latest load, and links to its detail", async () => {
  stubFetch({ [`GET ${LIST}`]: LISTED });
  renderWithTheme(<MastersView devUser="dev-data-steward" internalId={null} />);
  const row = await screen.findByTestId("security-row-AMZ000001");
  expect(within(row).getByText("NORTHWIND HOLDINGS")).toBeTruthy();
  expect(within(row).getByText("QWER")).toBeTruthy();
  expect(within(row).getByText("US0000000001")).toBeTruthy();
  expect(within(row).getByText("Yes")).toBeTruthy();
  expect(within(screen.getByTestId("security-row-AMZ000002")).getByText("No")).toBeTruthy();
  expect(within(row).getByRole("link", { name: "AMZ000001" }).getAttribute("href")).toBe("#/masters/AMZ000001");
  expect(screen.getByTestId("securities-count").textContent).toBe("2 securities");
});

test("the search asks the server with the words typed", async () => {
  const stub = stubFetch({ [`GET ${LIST}`]: LISTED, [`GET ${LIST}?q=qwer`]: { ...LISTED, total: 1, securities: [ROW] } });
  renderWithTheme(<MastersView devUser="dev-data-steward" internalId={null} />);
  await screen.findByTestId("security-row-AMZ000002");
  fireEvent.change(screen.getByTestId("securities-search"), { target: { value: "qwer" } });
  await vi.waitFor(() => expect(screen.queryByTestId("security-row-AMZ000002")).toBeNull());
  expect(stub.mock.calls.some(([u]) => String(u) === `${LIST}?q=qwer`)).toBe(true);
  expect(screen.getByTestId("securities-count").textContent).toBe("1 security");
});

test("the detail shows the sections in order, each field's load and its history", async () => {
  stubFetch({ [`GET ${LIST}/AMZ000001`]: DETAIL });
  renderWithTheme(<MastersView devUser="dev-data-steward" internalId="AMZ000001" />);
  await screen.findByTestId("security-AMZ000001");
  expect(screen.getAllByTestId(/^master-section-/).map((s) => s.getAttribute("data-testid"))).toEqual(
    ["master-section-A", "master-section-B", "master-section-C", "master-section-D", "master-section-E", "master-section-J"]);
  const isin = screen.getByTestId("master-field-A-ID_ISIN");
  expect(within(isin).getByText("US0000000001")).toBeTruthy();
  const name = screen.getByTestId("master-field-B-NAME");
  expect(within(name).getByText("NORTHWIND HOLDINGS GROUP")).toBeTruthy();
  expect(within(name).getByTestId("field-load").textContent).toBe(formatWhen("2026-12-03T08:00:00Z"));
  const history = within(name).getByTestId("field-history");
  expect(history.textContent).toContain("2 versions");
  expect(history.textContent).toContain("v1 NORTHWIND HOLDINGS");
  expect(within(screen.getByTestId("master-field-B-TICKER")).getByTestId("field-history").textContent).toBe("1 version");
  expect(screen.getByTestId("master-section-C").textContent).toContain("No value delivered");
  expect(screen.getByTestId("security-feed").getAttribute("href")).toBe(`#/feed/${FEED_ID}`);
  expect(screen.queryByRole("button", { name: /save|edit|delete/i })).toBeNull(); // read only
});

test("an invalid identifier is marked, and the decisions that named the security are listed (7.37b)", async () => {
  const bad = { ...DETAIL.sections[0].fields[1], value: "US0000000009",
                history: [{ version: 1, load_id: L1, value: "US0000000009", invalid_reason: "ISIN check digit is 9, should be 4" }] };
  stubFetch({ [`GET ${LIST}/AMZ000001`]: { ...DETAIL,
    sections: [{ ...DETAIL.sections[0], fields: [DETAIL.sections[0].fields[0], bad] }, ...DETAIL.sections.slice(1)],
    decisions: [{ conflict_id: "c1", decision: "same_as", decided_by: "dev-backend-team", at: "2026-12-03T09:00:00Z", load_id: L2 }] } });
  renderWithTheme(<MastersView devUser="dev-data-steward" internalId="AMZ000001" />);
  const isin = await screen.findByTestId("master-field-A-ID_ISIN");
  expect(within(isin).getByTestId("field-invalid").textContent).toBe("Invalid: ISIN check digit is 9, should be 4");
  expect(screen.getByTestId("security-decisions").textContent).toContain("Match conflict decided: same as this security");
  expect(screen.getByTestId("security-decisions").textContent).toContain("dev-backend-team");
});

// Phase 7.37c, T5: Providers (B, R, B+R) on the list and a "providers disagree" filter; a security's Gold copy view by
// section, each field's gold value, winner and each provider's value, disagreements marked, with the gold history.
test("the list shows who holds each security and filters to the ones whose providers disagree", async () => {
  const both = { ...ROW, providers: "B+R", disagree: true };
  const stub = stubFetch({ [`GET ${LIST}`]: { ...LISTED, securities: [both, { ...GONE, providers: "B", disagree: false }] },
                           [`GET ${LIST}?disagree=true`]: { ...LISTED, total: 1, securities: [both] } });
  renderWithTheme(<MastersView devUser="dev-data-steward" internalId={null} />);
  const row = await screen.findByTestId("security-row-AMZ000001");
  expect(within(row).getByTestId("security-providers").textContent).toBe("B+R");
  expect(within(screen.getByTestId("security-row-AMZ000002")).getByTestId("security-providers").textContent).toBe("B");
  fireEvent.click(screen.getByTestId("securities-disagree"));
  await vi.waitFor(() => expect(screen.queryByTestId("security-row-AMZ000002")).toBeNull());
  expect(stub.mock.calls.some(([u]) => String(u) === `${LIST}?disagree=true`)).toBe(true);
});

const G = (value: unknown, provider: string, hierarchy_version: number, load = L1) =>
  ({ value, provider, hierarchy_version, load_id: load, at: "2026-12-03T08:00:00Z" });
const GOLD = [
  { section: "B", title: "Security name and descriptive fields", fields: [
    { element: "name", label: "NAME", value: "NORTHWIND HOLDINGS", provider: "bloomberg",
      values: { bloomberg: "NORTHWIND HOLDINGS", refinitiv: "Northwind Holdings" }, disagree: true,
      history: [G("NORTHWIND HOLDINGS", "bloomberg", 1)] }] },
  { section: "E", title: "Equity-specific fields", fields: [
    { element: "eqy_sh_out", label: "EQY_SH_OUT", value: "1210.5", provider: "refinitiv",
      values: { bloomberg: "1200.25", refinitiv: "1210.5" }, disagree: true,
      history: [G("1200.25", "bloomberg", 1), G("1210.5", "refinitiv", 1, L2)] },
    { element: "market_cap", label: "MARKET_CAP", value: "1080.5", provider: "bloomberg",
      values: { bloomberg: "1080.5" }, disagree: false, history: [G("1080.5", "bloomberg", 1)] }] },
  { section: "other", title: "Other provider fields", fields: [
    { element: "ric", label: "RIC", value: "QWER.N", provider: "refinitiv", values: { refinitiv: "QWER.N" }, disagree: false,
      history: [G("QWER.N", "refinitiv", 1, L2)] }] },
];

test("the Gold copy view shows each field's winner beside every provider's value", async () => {
  stubFetch({ [`GET ${LIST}/AMZ000001`]: { ...DETAIL, providers: ["bloomberg", "refinitiv"], gold: GOLD } });
  renderWithTheme(<MastersView devUser="dev-data-steward" internalId="AMZ000001" />);
  await screen.findByTestId("security-AMZ000001");
  expect(screen.getByTestId("security-providers-held").textContent).toContain("Bloomberg, Refinitiv");
  fireEvent.click(screen.getByTestId("view-gold"));
  expect(screen.getAllByTestId(/^gold-section-/).map((s) => s.getAttribute("data-testid"))).toEqual(
    ["gold-section-B", "gold-section-E", "gold-section-other"]);
  expect(screen.getByTestId("gold-section-other").textContent).toContain("Other provider fields");
  const shares = screen.getByTestId("gold-field-eqy_sh_out");
  expect(within(shares).getByTestId("gold-value").textContent).toBe("1210.5");
  expect(within(shares).getByTestId("gold-winner").textContent).toBe("Refinitiv");
  expect(within(shares).getByTestId("gold-bloomberg").textContent).toBe("1200.25");
  expect(within(shares).getByTestId("gold-refinitiv").textContent).toBe("1210.5");
  expect(within(shares).getByTestId("gold-disagree").textContent).toBe("Providers disagree");
  expect(within(shares).getByTestId("gold-history").textContent).toContain("2 changes");
  const cap = screen.getByTestId("gold-field-market_cap");
  expect(within(cap).queryByTestId("gold-disagree")).toBeNull();
  expect(within(cap).getByTestId("gold-refinitiv").textContent).toBe("-");
  fireEvent.click(screen.getByTestId("view-copy"));
  expect(screen.getByTestId("master-section-A")).toBeTruthy();
});

test("an unknown security says so", async () => {
  stubFetch({});
  renderWithTheme(<MastersView devUser="dev-data-steward" internalId="AMZ999999" />);
  expect((await screen.findByTestId("masters-error")).textContent).toContain("Not found");
});
