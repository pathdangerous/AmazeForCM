import {
  apiGet, apiPost, type Defect, type DefectSeverity, type DefectSourceKind, type DefectStatus,
} from "./api";

// Phase 7.25, T5: what the Defects page reads and does (plan docs/plans/phase-7.25.md). Every answer is a typed outcome in a 200 body.

export type NextLoad = { load_id: string; received_at: string; trust_score: number | null };
export type DefectRowT = Defect & {
  due_at: string; overdue: boolean; age_days: number; recurred: boolean; next_load_passed: NextLoad | null;
};
export type DefectCounts = { by_status: Record<DefectStatus, number>; by_severity: Record<DefectSeverity, number>; active: number; overdue: number };
export type SlaDays = Record<DefectSeverity, number>;
export type DefectsAnswer =
  | { outcome: "defects_found"; page: number; page_size: number; total: number; as_of: string; sla_days: SlaDays; defects: DefectRowT[];
      counts: DefectCounts }
  | { outcome: "no_defects"; reason: "no_defects_raised" | "nothing_matches_the_filters"; sla_days: SlaDays; counts: DefectCounts };
export type DefectFilters = { status: string; severity: string; feed: string; assignee: string; source: string; age: string };
export const NO_FILTERS: DefectFilters = { status: "active", severity: "", feed: "", assignee: "", source: "", age: "" };

export const getDefects = (filters: DefectFilters, page: number, devUser: string) => {
  const q = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) if (value.trim() !== "") q.set(key, value.trim());
  if (page > 1) q.set("page", String(page));
  const query = q.toString();
  return apiGet<DefectsAnswer>(`/api/amaze/defects${query ? `?${query}` : ""}`, devUser);
};

export type TimelineEventT = {
  id: string; seq: number; defect_id: string; event: "raised" | "assigned" | "status" | "comment" | "severity" | "linked" | "reopened";
  from_value: string | null; to_value: string | null; actor: string; note: string | null; related_defect_id: string | null;
  related_number: string | null; detail: Record<string, unknown>; created_at: string;
};
export type DefectDetailAnswer =
  | { outcome: "defect_found"; defect: DefectRowT; description: string; evidence: Record<string, unknown>; events: TimelineEventT[];
      allowed_moves: string[]; duplicate_of: string | null; sla_days: SlaDays }
  | { outcome: "defect_not_found"; ref: string };
export const getDefect = (id: string, devUser: string) => apiGet<DefectDetailAnswer>(`/api/amaze/defects/${id}`, devUser);

export type DefectChange =
  | { outcome: "defect_changed"; defect: Defect; told: string[] }
  | { outcome: "defect_not_found"; ref: string }
  | { outcome: "move_not_allowed"; number: string; status: string; to: string; allowed: string[]; reason: string }
  | { outcome: "reason_required"; number: string }
  | { outcome: "duplicate_target_required"; number: string; reason: string }
  | { outcome: "assignee_not_allowed"; assignee: string }
  | { outcome: "defect_is_terminal"; number: string; status: string }
  | { outcome: "not_reopenable"; number: string; status: string }
  | { outcome: "already_open"; defect_id: string; number: string; status: string };

/** The sentence for a refusal, or null when the change was made. */
export function refusalOf(answer: DefectChange): string | null {
  switch (answer.outcome) {
    case "defect_changed": return null;
    case "defect_not_found": return "That defect does not exist any more.";
    case "move_not_allowed": return answer.reason;
    case "reason_required": return `${answer.number} cannot be set to won't fix without a reason.`;
    case "duplicate_target_required": return answer.reason;
    case "assignee_not_allowed": return `${answer.assignee} cannot be assigned: choose a person who uses the backend.`;
    case "defect_is_terminal": return `${answer.number} is ${answer.status.replaceAll("_", " ")}: it can no longer be changed (reopen it first).`;
    case "not_reopenable": return `${answer.number} is ${answer.status.replaceAll("_", " ")}: only a fixed, verified or closed defect is reopened.`;
    case "already_open": return `${answer.number} is already open for this source: reopen or follow that one.`;
  }
}

const post = (id: string, tail: string, body: unknown, devUser: string) =>
  apiPost<DefectChange>(`/api/amaze/defects/${id}/${tail}`, body, devUser);
export const assignDefect = (id: string, assignee: string, devUser: string) => post(id, "assign", { assignee }, devUser);
export const moveDefect = (id: string, to: string, devUser: string, extra: { note?: string; duplicate_of?: string } = {}) =>
  post(id, "status", { to, ...extra }, devUser);
export const commentDefect = (id: string, note: string, devUser: string) => post(id, "comment", { note }, devUser);
export const setDefectSeverity = (id: string, severity: DefectSeverity, devUser: string) => post(id, "severity", { severity }, devUser);
export const reopenDefect = (id: string, devUser: string) => post(id, "reopen", {}, devUser);

export const SOURCE_WORDS: Record<DefectSourceKind, string> = {
  exception_group: "exception group", drift_finding: "drift finding", held_load: "held load", failed_load: "failed load",
  pipeline_run: "pipeline run", delivery: "delivery", provider_referral: "referred to the provider",
  recurring_pattern: "recurring pattern", rule_failure: "rule fails load after load", manual: "entered by hand",
};
