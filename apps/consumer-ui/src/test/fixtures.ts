// Component checks (phase 7.5 plan, assumption 9): synthetic answers for a stubbed fetch. Synthetic data only.
import { MantineProvider } from "@mantine/core";
import { render } from "@testing-library/react";
import { createElement, type ReactElement } from "react";
import { vi } from "vitest";
import type { DomainGroup, ProductPage, QueryForm, QueryResult, QuerySpec, RequirementPage, SavedQuery, User } from "../api";
import { cssVariablesResolver, theme } from "../theme";

// Renders inside the app's MantineProvider (main.tsx does the same). jsdom has no matchMedia, which Mantine reads
// for the colour scheme (a stub that never matches: light), and no ResizeObserver (Table.ScrollContainer).
export function renderWithTheme(ui: ReactElement) {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: false, media: query, onchange: null, addEventListener: () => undefined,
    removeEventListener: () => undefined, addListener: () => undefined, removeListener: () => undefined,
    dispatchEvent: () => false,
  }));
  return render(createElement(MantineProvider, { theme, cssVariablesResolver, children: ui }));
}

export const USERS: User[] = [
  { id: "dev-requester", display_name: "Riley Requester", email: "riley@example.test", roles: ["requester"], app: "consumer" },
  { id: "dev-analyst", display_name: "Ari Analyst", email: "ari@example.test", roles: ["requester"], app: "consumer" },
];

export type Routes = Record<string, unknown>; // "GET /api/path?query" -> the JSON body; anything else is a 404

// A route answer with a status of its own: reply(422, { detail: { outcome: "bad_value", ... } }).
export class Reply {
  status: number;
  body: unknown;
  constructor(status: number, body: unknown) {
    this.status = status;
    this.body = body;
  }
}
export const reply = (status: number, body: unknown) => new Reply(status, body);

// Replaces global fetch: a request whose method and path are in `routes` gets that body with 200 (or the status of its Reply),
// any other 404. A function as the answer is called with the request body (parsed) and may return a body or a Reply.
export function stubFetch(routes: Routes) {
  const fetchStub = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    const key = `${(init?.method ?? "GET").toUpperCase()} ${url.replace(/^https?:\/\/[^/]+/, "")}`;
    if (key in routes) {
      let answer = routes[key];
      if (typeof answer === "function") answer = (answer as (body: unknown) => unknown)(init?.body ? JSON.parse(String(init.body)) : undefined);
      const status = answer instanceof Reply ? answer.status : 200;
      const body = answer instanceof Reply ? answer.body : answer;
      return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
    }
    return new Response(JSON.stringify({ detail: `not stubbed: ${key}` }), {
      status: 404, headers: { "Content-Type": "application/json" },
    });
  });
  vi.stubGlobal("fetch", fetchStub);
  return fetchStub;
}

// The answers every screen of the shell asks for.
export function shellRoutes(user: User = USERS[0]): Routes {
  return {
    "GET /api/dev/users": USERS,
    "GET /api/health": { status: "ok", database: "ok", adapters: {}, unavailable: [], four_eyes: true },
    "GET /api/me": user,
  };
}

// ---- one synthetic requirement page (task 15): onboarding from a picked source
export const REQUIREMENT_ID = "00000000-0000-4000-8000-0000000000a1";
const AT = "2026-11-18T09:00:00Z";

export function requirementPage(overrides: Partial<RequirementPage> = {}): RequirementPage {
  return {
    id: REQUIREMENT_ID, created_at: AT, title: "coupon rate", description: "", status: "onboarding",
    message: "Your data is getting onboarded; we will notify you once it is ready.", elements: ["coupon_rate"],
    terms: [], source: null, last_fetch: null, next_action: null, proposed_scope: null, scope: null, listed: [],
    choices: [], can_release: false, signoff_note: null,
    progress: { state: "setting_up", text: "Bond terms is registered; the backend team is setting up how its data is read and checked." },
    product: null, held_note: null, element_names: { coupon_rate: "Coupon rate" },
    ...overrides,
  };
}

// ---- phase 7.8, task 7.4: the catalogue and a product page (synthetic)
export const FRESHNESS = { released_at: "2026-11-18T12:44:00", rows: 150 };

export const CATALOGUE: DomainGroup[] = [
  { domain: "reference", label: "Reference data", products: [
    { code: "demo_bond_terms", name: "Bond terms", description: "Terms of bonds.", owner_id: "dev-owner",
      owner_name: "Olly Owner", visibility: "internal", freshness: FRESHNESS, access: "entitled", route: null },
  ] },
  { domain: "market", label: "Market data", products: [
    { code: "demo_prices", name: "Daily prices", description: "End of day prices.", owner_id: "dev-owner",
      owner_name: "Olly Owner", visibility: "restricted", freshness: null, access: "not_entitled_visible",
      route: "Ask Olly Owner for access to Daily prices" },
  ] },
];

export function productPage(overrides: Partial<ProductPage> = {}): ProductPage {
  return {
    outcome: "product_page", code: "demo_bond_terms", name: "Bond terms", description: "Terms of bonds.",
    domain: "reference", domain_label: "Reference data", owner: { id: "dev-owner", name: "Olly Owner" },
    visibility: "internal", access: "entitled", route: null, freshness: FRESHNESS,
    columns: ["coupon_rate", "maturity"],
    dictionary: [
      { element_key: "coupon_rate", name: "Coupon rate", definition: "Yearly interest rate.", data_type: "decimal",
        unit: "percent", label: "Coupon" },
      { element_key: "maturity", name: "Maturity date", definition: "Date the bond ends.", data_type: "date",
        unit: null, label: "Maturity" },
    ],
    ...overrides,
  };
}

// ---- phase 7.27: get this data (synthetic)
export const BOND_FORM: QueryForm = {
  outcome: "query_form", code: "demo_bond_terms", name: "Bond terms", columns: [
    { key: "issuer", label: "Issuer", definition: "Who issued the bond.", data_type: "string", unit: null,
      operators: ["=", "!=", "in", "contains", "starts_with", "is_null", "not_null"], values: ["Acme", "Globex", "Initech"] },
    { key: "coupon_rate", label: "Coupon", definition: "Yearly interest rate.", data_type: "decimal", unit: "percent",
      operators: ["=", "!=", "<", "<=", ">", ">=", "between", "in", "is_null", "not_null"], values: [] },
    { key: "maturity", label: "Maturity", definition: "Date the bond ends.", data_type: "date", unit: null,
      operators: ["=", "!=", "<", "<=", ">", ">=", "between", "in", "is_null", "not_null"], values: [] },
    { key: "callable", label: "Callable", definition: "Whether the issuer may repay early.", data_type: "boolean", unit: null,
      operators: ["=", "!=", "is_null", "not_null"], values: [] },
  ],
};

export const WHOLE: QuerySpec = { columns: ["issuer", "coupon_rate", "maturity", "callable"], filters: [], sort: [] };
export const PROPOSED: QuerySpec = {
  columns: ["issuer", "coupon_rate"], sort: [],
  filters: [{ column: "coupon_rate", op: ">", value: "4", value2: null, values: [] }],
};
export const AS_OF = { load_id: "3f2a91c4-0000-4000-8000-000000000001", released_at: "2026-11-18T12:44:00Z" };

export function queryResult(overrides: Partial<QueryResult> = {}, rows = 3): QueryResult {
  return {
    outcome: "query_result", run_id: "00000000-0000-4000-8000-0000000000b1", as_of: AS_OF, rows_matched: rows, rows_total: 150,
    dropped: [], page: {
      keys: ["issuer", "coupon_rate"], columns: ["Issuer", "Coupon"], data_types: ["string", "decimal"], offset: 0, limit: 50,
      rows: Array.from({ length: Math.min(rows, 50) }, (_, i) => [`Issuer ${i + 1}`, `${i + 4}.5`]),
    },
    ...overrides,
  };
}

export function savedQuery(overrides: Partial<SavedQuery> = {}): SavedQuery {
  return {
    outcome: "saved_query", id: "00000000-0000-4000-8000-0000000000c1", name: "High coupons", product_code: "demo_bond_terms",
    version: 2, spec: PROPOSED, asks_for: "2 columns · 1 filter", created_at: "2026-11-18T12:00:00Z", updated_at: "2026-11-19T12:00:00Z",
    last_run_at: null, status: "ok", removed: [], route: null, ...overrides,
  };
}
