// Fetch helpers and types for the Amaze API. Phase 2 adds apiPost and the consumer types, so this file
// is no longer identical to backend-ui's copy (phase 2 plan, assumption 41).

export type Health = {
  status: "ok" | "error";
  database: "ok" | "unreachable" | "not_configured";
  adapters: Record<string, string>;
  unavailable: string[]; // selected adapters that are still Azure stubs
};

export type User = {
  id: string;
  display_name: string;
  email: string;
  roles: string[];
  app: "backend" | "consumer";
};

// ---- step 17

export type Match = {
  elements: { key: string; ticked: boolean }[];
  ambiguous: { phrase: string; candidates: string[] }[];
  domains: string[];
  terms: string[];
};

export type ProductSummary = { code: string; name: string; description: string; domain: string; element_keys: string[] };

export type Hit =
  | { outcome: "found"; product: ProductSummary }
  | { outcome: "not_entitled_visible"; product: ProductSummary; route: string };

// element_names: the glossary name of every element the requester can tick (key -> name).
export type Discovery = { match: Match; hits: Hit[]; element_names: Record<string, string> };

// ---- routing and step 01

export type RoutingOutcome = "reuse" | "compose" | "create_product" | "raise_requirement";

export type RequestResult = {
  request_id: string;
  // product is set for reuse; entitled false means "Access restricted"
  routing: { outcome: RoutingOutcome; product?: { entitled: boolean } };
  requirement: { outcome: "defined" | "element_not_in_glossary"; requirement: { id: string; status: string } } | null;
  message: string;
  notes: string[];
  notified: string[];
};

export type RequestSummary = {
  id: string;
  created_at: string;
  query: string;
  outcome: RoutingOutcome;
  product_codes: string[];
  message: string;
  requirement_id: string | null;
  requirement_status: string | null;
};

// ---- phase 3: the custom data product

export type SourceConditions = {
  licence: string;
  permitted_use: string;
  redistribution: string;
  external_approvals: string[];
};

export type SourceSummary = { code: string; name: string; provider: string; visibility: string; conditions: SourceConditions };

// 3b: the scope S1 proposes, the sources S2 lists, and the history of choices.
export type ScopeProposed = {
  proposal_id: string;
  visibility: "public" | "private";
  provider: string;
  where_to_search: string[];
  reason: string;
};

export type SourceCandidate = {
  proposal_id: string;
  rank: number;
  source: SourceSummary;
  coverage: { elements: string[]; terms: string[]; missing: string[] };
  reason: string;
};

export type ChoiceOnPage = {
  version: number;
  action: "selected" | "released";
  source_code: string;
  source_name: string;
  reason: "source_down_n_days" | "requester_asked" | "candidate_rejected" | null;
  at: string;
};

export type NextAction = "find_source" | "confirm_scope" | "ask_for_scope" | "list_sources" | "pick_source";

export type RequirementPage = {
  id: string;
  created_at: string;
  title: string;
  description: string;
  status: string;
  message: string;
  elements: string[];
  terms: string[];
  source: (SourceSummary & { feed_code: string }) | null;
  last_fetch: { outcome: "fetched" | "source_down"; at: string; detail: string | null } | null;
  next_action: NextAction | null;
  proposed_scope: ScopeProposed | null;
  scope: { visibility: string; provider: string; where_to_search: string[]; version: number } | null;
  listed: SourceCandidate[];
  choices: ChoiceOnPage[];
  can_release: boolean;
  // Phase 4: the gaps of an accepting sign-off, shown under the onboarding message.
  signoff_note: string | null;
  // Phase 7: where the data is while onboarding; the product once ready or restricted; a later held delivery.
  progress: { state: "checking_file" | "setting_up" | "approved" | "delivery_held" | "part_missing"; text: string } | null;
  product: { code: string; name: string; entitled: boolean; route: string | null } | null;
  held_note: string | null;
  element_names: Record<string, string>; // phase 7.5, P1: key -> current glossary name
};

export type Notification = { id: string; created_at: string; subject: string; body: string; link: string | null;
                             read_at: string | null };

type FetchOutcome = { outcome: "fetched" | "source_down" } | null;

export type FindSourceResponse = {
  check: { outcome: "known_source" | "no_known_source"; reason?: string };
  fetch: FetchOutcome;
  // S1's typed result with no known source: the proposed scope, or no_fit (no channel to search)
  scope: ScopeProposed | { outcome: "no_fit"; reason: string } | null;
  message: string;
  requirement: RequirementPage;
};

// Every 3b step answers with its result, the requester's message and the page after it.
export type StepResponse = {
  result: { outcome?: string; [key: string]: unknown };
  fetch?: FetchOutcome;
  message: string;
  requirement: RequirementPage;
};

// ---- 3b: the DiscoveryAssistant beside the search

export type Suggestion = { term: string; element_key: string; element_name: string; reason: string; products: Hit[] };
export type Assistance = { log_id: string | null; suggestions: Suggestion[] };

// ---- phase 7.8, task 7.4: the catalogue and a product's page (core/steps/product_page.py)

export type Freshness = { released_at: string; rows: number };
export type CatalogueProduct = {
  code: string; name: string; description: string; owner_id: string; owner_name: string; visibility: string;
  freshness: Freshness | null; access: "entitled" | "not_entitled_visible"; route: string | null;
  paused_since?: string | null; // phase 7.9: the product's feed is paused since this moment
};
export type DomainGroup = { domain: string; label: string; products: CatalogueProduct[] };
export type DictionaryRow = {
  element_key: string; name: string; definition: string; data_type: string; unit: string | null; label: string;
};
export type ProductPage = {
  outcome: "product_page"; code: string; name: string; description: string; domain: string; domain_label: string;
  owner: { id: string; name: string }; visibility: string; access: "entitled" | "not_entitled_visible";
  route: string | null; freshness: Freshness | null; columns: string[]; dictionary: DictionaryRow[];
  paused_since?: string | null; // phase 7.9
  not_loaded?: { ignored: string[]; waiting_for_glossary: string[]; on_hold?: string[] }; // phase 7.22: source columns the loads leave out, by name
  update_frequency?: string | null; // phase 7.21: "Updated daily", "Updated on business days", ... or "One-time load"
  // Latest released-load metadata, returned only for entitled users.
  certification?: { trust_score: number; rows: number; flagged_rows: number } | null;
  lineage?: { stage: string; name: string; rows: number | null }[];
};

export const productPath = (code: string, tail = "") => `/api/consumer/products/${encodeURIComponent(code)}${tail}`;
export const catalogue = (devUser: string) => apiGet<DomainGroup[]>("/api/consumer/catalogue", devUser);

// ---- phase 7.27: get this data (plan docs/plans/phase-7.27.md, section 5)

export type DataType = "string" | "integer" | "decimal" | "date" | "datetime" | "boolean";
export type Operator = "=" | "!=" | "<" | "<=" | ">" | ">=" | "between" | "in" | "contains" | "starts_with" | "is_null" | "not_null";
export type Filter = { column: string; op: Operator; value: string | null; value2: string | null; values: string[] };
export type SortKey = { column: string; direction: "asc" | "desc" };
export type QuerySpec = { columns: string[]; filters: Filter[]; sort: SortKey[] };
export type FormColumn = {
  key: string; label: string; definition: string; data_type: DataType; unit: string | null; operators: Operator[]; values: string[];
};
export type QueryForm = { outcome: "query_form"; code: string; name: string; columns: FormColumn[] };
export type QueryProposed = { outcome: "query_proposed"; proposal_id: string; log_id: string; spec: QuerySpec; notes: string[] };
export type AsOf = { load_id: string; released_at: string };
export type ResultPage = { keys: string[]; columns: string[]; data_types: string[]; rows: unknown[][]; offset: number; limit: number };
export type QueryResult = {
  outcome: "query_result"; run_id: string; as_of: AsOf; rows_matched: number; rows_total: number; dropped: string[]; page: ResultPage;
};
export type ResultPageOut = { outcome: "result_page"; run_id: string; as_of: AsOf; rows_matched: number; page: ResultPage };
export type SavedStatus = "ok" | "columns_removed" | "product_gone" | "not_entitled" | "no_released_data";
export type SavedQuery = {
  outcome: "saved_query"; id: string; name: string; product_code: string; version: number; spec: QuerySpec; asks_for: string;
  created_at: string; updated_at: string; last_run_at: string | null; status: SavedStatus; removed: string[]; route: string | null;
};
export type RemovedColumn = { key: string; label: string; in_filter: boolean; in_sort: boolean };

// A typed refusal of a query endpoint: the status and the body's `detail` ({outcome, ...}), so a page can say which filter.
export type Refusal = {
  outcome: string; route?: string; code?: string; column?: string; where?: string; index?: number; op?: string; data_type?: string;
  allowed?: string[]; value?: string | null; reason?: string; matches?: number; limit?: number; seconds?: number;
  columns?: RemovedColumn[];
};

export class Refused extends Error {
  status: number;
  detail: Refusal;
  constructor(status: number, detail: Refusal) {
    super(detail.outcome);
    this.status = status;
    this.detail = detail;
  }
}

async function call(path: string, devUser: string, init: RequestInit = {}): Promise<Response> {
  const response = await fetch(path, { ...init, headers: { ...headersFor(devUser), ...(init.body ? { "Content-Type": "application/json" } : {}) } });
  if (response.ok) return response;
  let detail: unknown;
  try {
    detail = ((await response.clone().json()) as { detail?: unknown }).detail;
  } catch {
    detail = undefined;
  }
  if (detail && typeof detail === "object" && typeof (detail as Refusal).outcome === "string") {
    throw new Refused(response.status, detail as Refusal);
  }
  throw await failure(path, response);
}

export async function productGet<T>(path: string, devUser: string): Promise<T> {
  return (await (await call(path, devUser)).json()) as T;
}

const send = async <T>(path: string, devUser: string, body?: unknown, method = "POST"): Promise<T> =>
  (await (await call(path, devUser, { method, ...(body === undefined ? {} : { body: JSON.stringify(body) }) })).json()) as T;

export const queryForm = (code: string, devUser: string) => productGet<QueryForm>(productPath(code, "/query/form"), devUser);
export const proposeQuery = (code: string, request: string, devUser: string) =>
  send<QueryProposed>(productPath(code, "/query/propose"), devUser, { request });
export const startOver = (code: string, proposalId: string, devUser: string) =>
  send<{ outcome: "query_rejected" }>(productPath(code, `/query/proposals/${proposalId}/reject`), devUser);
export const runQuery = (code: string, spec: QuerySpec, proposalId: string | null, devUser: string) =>
  send<QueryResult>(productPath(code, "/query/runs"), devUser, { spec, ...(proposalId ? { proposal_id: proposalId } : {}) });
export const resultPage = (runId: string, offset: number, limit: number, devUser: string) =>
  productGet<ResultPageOut>(`/api/consumer/query/runs/${runId}/page?offset=${offset}&limit=${limit}`, devUser);

export const listSaved = (devUser: string) => productGet<SavedQuery[]>("/api/consumer/saved-queries", devUser);
export const saveQuery = (body: { product_code: string; name: string; spec: QuerySpec; proposal_id?: string | null }, devUser: string) =>
  send<SavedQuery>("/api/consumer/saved-queries", devUser, body);
export const newVersion = (id: string, body: { name: string; spec: QuerySpec }, devUser: string) =>
  send<SavedQuery>(`/api/consumer/saved-queries/${id}/versions`, devUser, body);
export const archiveSaved = (id: string, devUser: string) =>
  send<{ outcome: "archived" }>(`/api/consumer/saved-queries/${id}/archive`, devUser);
export const runSaved = (id: string, drop: string[], devUser: string) =>
  send<QueryResult>(`/api/consumer/saved-queries/${id}/run`, devUser, { drop });

// A saved query as an API (phase 7.34). The key is in the create answer only.
export type ApiKeyInfo = { id: string; label: string; created_at: string; last_used_at: string | null; revoked: boolean; revoked_at: string | null };
export type ApiKeysListed = { outcome: "api_keys_listed"; saved_query_id: string; keys: ApiKeyInfo[] };
export type ApiKeyCreated = { outcome: "api_key_created"; id: string; label: string; created_at: string; key: string };
export const apiDataPath = (savedId: string) => `/api/market/v1/saved-queries/${savedId}/data?format=json`;
export const listApiKeys = (id: string, devUser: string) => productGet<ApiKeysListed>(`/api/consumer/saved-queries/${id}/api-keys`, devUser);
export const createApiKey = (id: string, label: string, devUser: string) =>
  send<ApiKeyCreated>(`/api/consumer/saved-queries/${id}/api-keys`, devUser, { label });
export const revokeApiKey = (keyId: string, devUser: string) =>
  send<{ outcome: "api_key_revoked"; id: string }>(`/api/consumer/api-keys/${keyId}/revoke`, devUser);

// A download needs the dev-user header, which a plain link cannot send: fetch, then save the Blob.
async function saveFile(path: string, filename: string, devUser: string): Promise<void> {
  const blob = await (await call(path, devUser)).blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}
export type FileKind = "csv" | "xlsx" | "json" | "txt"; // json and txt: phase 7.34
export const downloadWhole = (code: string, kind: FileKind, devUser: string) =>
  saveFile(productPath(code, `/download.${kind}`), `${code}.${kind}`, devUser);
export const downloadRun = (runId: string, code: string, kind: FileKind, devUser: string) =>
  saveFile(`/api/consumer/query/runs/${runId}/download.${kind}`, `${code}-query.${kind}`, devUser);

// What a refusal says to the person, in a sentence. Anything this does not know is shown as its outcome.
export function describeRefusal(r: Refusal): string {
  switch (r.outcome) {
    case "not_entitled": return r.route ?? "Access has not been granted to this product.";
    case "no_released_data": return "No data has been released for this product yet.";
    case "product_not_found": return "This product does not exist or was removed.";
    case "too_many_rows": return `This result has ${r.matches} rows; a download is limited to ${r.limit}. Ask for a part instead.`;
    case "timed_out": return `The data took longer than ${r.seconds} seconds to prepare. Ask for a part instead.`;
    case "unknown_column": return `Column ${r.column} is not in this product any more.`;
    case "bad_operator_for_type": return `"${r.op}" is not allowed for a ${r.data_type} column. Use one of: ${(r.allowed ?? []).join(", ")}.`;
    case "bad_value": return `${r.value ?? "That value"}: ${r.reason}`;
    case "bad_spec": return r.reason ?? "The query is not valid.";
    case "nothing_left": return "No column is left to show, so nothing can run. Edit the query.";
    default: return r.reason ?? r.outcome;
  }
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

function headersFor(devUser?: string): Record<string, string> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (devUser) headers["X-Dev-User"] = devUser;
  return headers;
}

// The API's own reason: FastAPI's detail is a sentence, or a list of validation errors.
async function failure(path: string, response: Response): Promise<ApiError> {
  let message = `${path} returned HTTP ${response.status}`;
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string") message = body.detail;
    else if (Array.isArray(body.detail)) {
      message = body.detail.map((d: { loc?: unknown[]; msg?: string }) =>
        `${(d.loc ?? []).slice(1).join(".") || "input"}: ${d.msg ?? "invalid"}`).join("; ");
    }
  } catch {
    // no JSON body: keep the status line
  }
  return new ApiError(response.status, message);
}

// GET a JSON endpoint. acceptStatuses lists non-2xx statuses whose body is still wanted (health's 503).
export async function apiGet<T>(path: string, devUser?: string, acceptStatuses: number[] = []): Promise<T> {
  const response = await fetch(path, { headers: headersFor(devUser) });
  if (!response.ok && !acceptStatuses.includes(response.status)) throw await failure(path, response);
  return (await response.json()) as T;
}

export async function apiPost<T>(path: string, body: unknown, devUser?: string): Promise<T> {
  const response = await fetch(path, {
    method: "POST",
    headers: { ...headersFor(devUser), "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw await failure(path, response);
  return (await response.json()) as T;
}

const UNREACHABLE = "API unreachable. Is it running on port 8000?";

// A sentence for the person, never a bare status code.
export function describeError(err: unknown): string {
  if (err instanceof ApiError) {
    // The Vite dev proxy answers 502 (or 504) when the API on port 8000 is not running.
    if (err.status === 502 || err.status === 504) return UNREACHABLE;
    if (err.status === 401) return "Not signed in: choose a dev user above.";
    if (err.status === 403) return "Not allowed: the marketplace is for requesters.";
    if (err.status === 422) return `Not accepted: ${err.message}`;
    if (err.status === 503) return `Service unavailable: ${err.message}`;
    return err.message;
  }
  return UNREACHABLE;
}
