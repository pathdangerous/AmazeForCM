// Small fetch helper for the Amaze API, plus the shapes backend-ui reads.
// consumer-ui has its own copy of the helper (plan, phase 0 assumption 14).

export type Health = {
  status: "ok" | "error";
  database: "ok" | "unreachable" | "not_configured";
  adapters: Record<string, string>;
  unavailable: string[]; // selected adapters that are still Azure stubs
  four_eyes?: boolean; // REQUIRE_FOUR_EYES as the database says it (phase 7.8)
};

export type User = {
  id: string;
  display_name: string;
  email: string;
  roles: string[];
  app: "backend" | "consumer";
};

export type DomainCount = { domain: string; label: string; count: number };

// Read-only operational facts. Missing certification is null, never a fabricated zero.
export type OperationsOverview = {
  days: number;
  // phase 7.12, T5: deliveries that drifted in the period, and the actions selected in it by who carries them out
  drift_events?: { load_id: string; feed_id: string; feed_code: string; at: string; outcome: string | null; new_columns: number;
                   missing_columns: number; type_changes: number; order_changed: boolean }[];
  actions?: { by_agent: number; by_hand: number; pending: number };
  // phase 7.14, T4: exception groups resolved by agent proposals and by hand; open and waiting groups; reruns
  exceptions?: { by_agent: number; by_hand: number; open: number; waiting_for_owner: number; reruns_released: number;
                 reruns_still_held: number };
  defects?: OpenDefectCounts; // phase 7.25: the open defects by severity and how many are overdue
  feeds_live: number;
  feeds_paused: number;
  onboardings_active: number;
  loads_count: number;
  average_trust_score: number | null;
  release_threshold: number;
  quality: null | {
    rows: number; flagged_rows: number; passing_rows: number; pass_percent: number;
    by_feed: { feed_id: string; feed_code: string; flagged_rows: number }[];
  };
  pending_decisions: {
    proposal_id: string; feed_id: string; feed_code: string; feed_name: string; session_id: string | null;
    kind: string; summary: string; agent: string; confidence: number | null;
  }[];
  recent_loads: {
    id: string; feed_id: string; feed_code: string; feed_name: string; source_code: string | null;
    received_at: string; status: string; purpose: string; rows: number | null;
    flagged_rows: number | null; trust_score: number | null;
  }[];
};

export type GlossaryElement = {
  id: string;
  created_at: string;
  key: string;
  version: number;
  name: string;
  domain: string;
  data_type: string;
  definition: string;
  aliases: string[];
  created_by: string;
  proposal_id: string | null;
};

export type ElementDetail = { element: GlossaryElement; history: GlossaryElement[] };

export type Feed = {
  id: string;
  created_at: string;
  code: string;
  name: string;
  stage: "candidate" | "registered" | "paused" | "rejected"; // registered = live; paused (phase 7.9) = live, not fetched
  requirement_id: string | null;
  owner_id: string | null;
  source_ref: string | null;
  registered_at: string | null;
};

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

// GET a JSON endpoint. acceptStatuses lists non-2xx statuses whose body is still wanted (health's 503).
export async function apiGet<T>(path: string, devUser?: string, acceptStatuses: number[] = []): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (devUser) headers["X-Dev-User"] = devUser;
  const response = await fetch(path, { headers });
  if (!response.ok && !acceptStatuses.includes(response.status)) {
    throw new ApiError(response.status, `${path} returned HTTP ${response.status}`);
  }
  return (await response.json()) as T;
}

// ---- phase 7.12, T3: generated code, versioned (read only; nothing here edits code)

export type CodeVersionSummary = {
  version: number; sha256: string; approved_by: string; created_at: string; paths: string[];
  test_load_result: Record<string, unknown>;
};
export type CodeVersionDetail = CodeVersionSummary & { files: Record<string, string> };
export type CodePreview = { sha256: string; files: Record<string, string>; differs_from_latest: boolean };
export type CodeFileDiff = { path: string; change: "added" | "removed" | "changed"; diff: string };
export type CodeDiff = { from_version: number; to_version: number | null; files: CodeFileDiff[] };

const FEEDS_API = "/api/amaze/feeds";
export const getCodeVersions = (feedId: string, devUser: string) => apiGet<CodeVersionSummary[]>(`${FEEDS_API}/${feedId}/code`, devUser);
export const getCodeVersion = (feedId: string, version: number, devUser: string) =>
  apiGet<CodeVersionDetail>(`${FEEDS_API}/${feedId}/code/${version}`, devUser);
export const getCodePreview = (feedId: string, devUser: string) => apiGet<CodePreview>(`${FEEDS_API}/${feedId}/code/preview`, devUser);
export const getCodeDiff = (feedId: string, from: number, to: number | null, devUser: string) =>
  apiGet<CodeDiff>(`${FEEDS_API}/${feedId}/code/diff?from=${from}${to ? `&to=${to}` : ""}`, devUser);

// ---- phase 7.17: the code pipeline (commit, SQL parse, sandbox rule check, test load, result)
export type PipelineStage = { stage: "commit" | "sql_parse" | "rule_check" | "test_load"; status: "passed" | "failed" | "skipped"; log: string[] };
export type PipelineOutcome = "passed" | "failed_at_commit" | "failed_at_sql_parse" | "failed_at_rule_check" | "failed_at_test_load";
export type PipelineRun = {
  id: string; created_at: string; feed_id: string; code_sha256: string; commit_hash: string | null; commit_created: boolean;
  stages: PipelineStage[]; outcome: PipelineOutcome; run_by: string; code_version: number | null;
};
export const getPipelineRuns = (feedId: string, devUser: string) =>
  apiGet<PipelineRun[]>(`/api/amaze/feeds/${feedId}/pipeline-runs`, devUser);
export const runPipeline = (feedId: string, devUser: string) =>
  apiPost<PipelineRun>(`/api/amaze/feeds/${feedId}/pipeline-runs`, {}, devUser);

// ---- phase 7.12, T4: drift on a new delivery
export type DriftAction = {
  proposal_id: string; action: string; columns: string[]; params: Record<string, string>; applied_by: "agent" | "manual";
  reason: string; origin: "rule" | "manual"; status: "pending" | "approved" | "rejected" | "superseded";
};
export type DriftReport = {
  new_columns: string[]; missing_columns: string[]; order_changed: boolean; order_before: string[]; order_after: string[];
  type_changes: { column: string; was: string; now: string }[]; rule_rises: { rule_key: string; was: number; now: number }[];
};
export type DriftView = { load_id: string | null; report: DriftReport; actions: DriftAction[] };
export const getDrift = (feedId: string, devUser: string) => apiGet<DriftView>(`/api/amaze/feeds/${feedId}/drift`, devUser);
export const addDriftAction = (feedId: string, body: { action: string; columns: string[]; reason: string }, devUser: string) =>
  apiPost<DriftView>(`/api/amaze/feeds/${feedId}/drift/actions`, body, devUser);

// ---- phase 7.14: exceptions of a load (a flagged row and one rule), grouped by rule and value pattern
export type ExceptionSample = { row_number: number; values: Record<string, unknown> };
export type GroupFix = {
  proposal_id: string; kind: string; action: "transformation" | "waive" | "refer" | "none"; reason: string;
  origin: string; author: string | null; status: string; approvals: number; required_approver_roles: string[];
  steps: Record<string, unknown>[];
};
export type ExceptionGroup = {
  group_key: string; rule_key: string; description: string | null; elements: string[]; pattern: string;
  exceptions: number; samples: ExceptionSample[]; state: string; fix?: GroupFix | null;
};
export type LoadExceptions = {
  load_id: string; feed_id: string; status: string; can_fix: boolean; rows: number; flagged_rows: number;
  exceptions: number; total_groups: number; limit: number; offset: number; groups: ExceptionGroup[];
};
export type LoadExceptionCounts = {
  load_id: string; received_at: string; status: string; purpose: string; rows: number; flagged_rows: number; exceptions: number;
};
export const getFeedExceptions = (feedId: string, devUser: string) =>
  apiGet<LoadExceptionCounts[]>(`/api/amaze/feeds/${feedId}/exceptions`, devUser);
export const getLoadExceptions = (loadId: string, devUser: string, offset = 0) =>
  apiGet<LoadExceptions>(`/api/amaze/loads/${loadId}/exceptions?offset=${offset}`, devUser);
// ---- phase 7.24: the Exception manager (every group of every held load, across feeds; read only)
export type ManagedStatus = "open" | "fix_proposed" | "waiting_owner" | "referred_to_provider" | "resolved" | "rerun_held"
  | "rerun_released";
export const MANAGED_STATUSES: ManagedStatus[] = ["open", "fix_proposed", "waiting_owner", "referred_to_provider", "resolved",
  "rerun_held", "rerun_released"];
export type ManagedDecision = { step: number; role: string; decided_by: string; decision: string; note: string | null; at: string };
export type ManagedGroup = {
  load_id: string; feed_id: string; feed_code: string; product_code: string | null; rule_key: string; rule_id: string | null;
  description: string | null; elements: string[]; group_key: string; pattern: string; rows_flagged: number;
  samples: ExceptionSample[]; first_seen: string; age_days: number; status: ManagedStatus; next_role: string | null;
  next_person: string | null; fix: GroupFix | null; decisions: ManagedDecision[]; consumers: number;
  kind?: "exceptions" | "rule_error";  // 7.33b: a rule that could not run (its description holds the error)
};
export type ManagerCounts = {
  by_status: Record<string, number>; by_feed: { feed_id: string; feed_code: string; groups: number }[];
  by_rule: { rule_key: string; groups: number }[];
  by_load?: { load_id: string; feed_code: string; received_at: string; version: number | null; groups: number }[];
};
export type ExceptionManagerAnswer =
  | { outcome: "exceptions_found"; page: number; page_size: number; total: number; as_of: string; groups: ManagedGroup[]; counts: ManagerCounts }
  | { outcome: "no_exceptions"; reason: "no_held_load_has_exceptions" | "nothing_matches_the_filters"; counts: ManagerCounts }
  | { outcome: "feed_not_found"; feed: string };
export type ManagerFilters = { feed: string; rule: string; status: ManagedStatus | ""; age: string; load: string };
export function getExceptionManager(filters: ManagerFilters, page: number, devUser: string) {
  const query = new URLSearchParams();
  if (filters.feed) query.set("feed", filters.feed);
  if (filters.rule) query.set("rule", filters.rule);
  if (filters.status) query.set("status", filters.status);
  if (filters.age.trim() !== "" && Number.isInteger(Number(filters.age)) && Number(filters.age) >= 0) query.set("age", filters.age.trim());
  if (filters.load) query.set("load", filters.load);
  query.set("page", String(page));
  return apiGet<ExceptionManagerAnswer>(`/api/amaze/exceptions?${query}`, devUser);
}

// ---- phase 7.24: Monitoring, one row per registered feed for one UTC day (read only)
export type DeliveryDay = "on_time" | "late" | "missing" | "awaited" | "unexpected" | "not_due" | "not_scheduled" | "one_time";
export type MonitoringSeverity = "red" | "amber" | "green";
export type MonitoringRow = {
  feed_id: string; feed_code: string; feed_name: string; owner_id: string | null; product_code: string | null;
  schedule_kind: "recurring" | "one_time" | "not_set"; schedule: string | null;
  delivery: { status: DeliveryDay; late_minutes: number | null; due_at: string | null; received_at: string | null;
              load_id: string | null; unexpected_loads: number };
  last_load: { load_id: string; status: string; received_at: string; trust_score: number | null; rows: number | null;
               flagged_rows: number | null } | null;
  held_loads: number; open_exception_groups: number; open_drift_findings: number; breaking_drift: boolean;
  pipeline: { outcome: string; at: string; run_by: string } | null; next_expected: string | null; consumers: number;
  severity: MonitoringSeverity; reasons: string[];
  open_defects?: OpenDefectCounts; // phase 7.25: shown, never a reason for red or amber
  on_call?: OnCallItemT[]; // phase 7.40, T3: empty when nothing is open
};
// Phase 7.40, T3: what the person on call needs for one open breach, held load or dependency wait.
export type OnCallItemT = {
  event: string; event_name: string; since: string; breach_id: string | null; load_id: string | null;
  level: number | null; side: SlaSide | null; impact: string | null;
  teams: { name: string; on_call: string | null; group_email: string | null }[]; no_team: string | null;
  next_step: string;
  next_level: { level: number; side: SlaSide; at: string | null; teams: string[] } | null; no_next: string | null;
};
export type MonitoringAlert = { at: string; kind: "delivery_missing" | "load_held" | "impact"; feed_id: string | null;
                                feed_code: string; severity: string | null; text: string };
export type MonitoringAnswer =
  | { outcome: "monitoring_shown"; date: string; is_today: boolean; as_of: string; counts: Record<MonitoringSeverity, number>;
      rows: MonitoringRow[]; alerts: MonitoringAlert[]; history_note: string | null; defects?: OpenDefectCounts }
  | { outcome: "no_registered_feeds" }
  | { outcome: "date_in_future"; date: string; today: string };
export const getMonitoring = (day: string | null, devUser: string) =>
  apiGet<MonitoringAnswer>(`/api/amaze/monitoring${day ? `?date=${day}` : ""}`, devUser);

// ---- phase 7.31: SLAs by event, with escalation levels (a person's setting; the check is code)
// phase 7.39: one SLA table per feed: events from the catalogue, each with a ladder of team rows (level, after, side, team,
// channels, impact). The 7.31 body is still accepted by the server; the UI posts this shape only.
export type SlaSide = "receiver" | "sender";
export type SlaEventCode = "waiting_for_file" | "upstream_delayed" | "running_long" | "wrong_format" | "empty_file"
  | "exceptions_over_tolerance" | "load_failed";
export type SlaChannel = "in_app" | "email" | "sms";
export type SlaLadderRowT = { level: number; after: number; side: SlaSide; team_id: string; channels: SlaChannel[];
  impact: string | null };
export type EventSlaT = { event: SlaEventCode; sla_minutes: number | null; ladder: SlaLadderRowT[] };
export type SlaTableBody = { events: EventSlaT[]; note?: string | null };
export type SlaConfigT = SlaTableBody & { id: string; feed_id: string; version: number; created_at: string; decided_by: string };
export type SlaEventTypeT = { code: string; name: string; description: string; fires_when: string;
  sla_kind: "minutes" | "wait_period" | "at_outcome" | "none"; notifies: boolean };
export type ContactSendT = { contact_id: string; name: string; channel: "inapp" | "external_pending"; email: string | null;
  user_id: string | null };
export type TeamSendT = { team_id: string; team_version: number; name: string; on_call: string | null; channel: SlaChannel;
  status: "sent" | "not_sent"; address: string | null; impact: string | null; users: string[] };
export type SlaBreachT = { id: string; feed_id: string; event: string; due_at: string | null; load_id: string | null;
  breached_at: string; opened_at: string; detail: string; closed_at: string | null; closed_reason: string | null;
  line?: string; // phase 7.39: Monitoring's reason for this breach (the notice line of the highest level sent)
  sends: { level: number; recipients: string[]; sent_at: string; side?: SlaSide; contacts?: ContactSendT[]; teams?: TeamSendT[] }[] };
type SlaChoices = { arrived_not_loaded: boolean; backend_users: string[]; contacts?: ContactT[]; teams?: TeamT[];
  catalogue?: SlaEventTypeT[]; wait_minutes?: number | null };
export type SlaAnswer =
  | ({ outcome: "sla_shown"; feed_id: string; current: SlaConfigT; versions: SlaConfigT[]; breaches: SlaBreachT[];
      counts: Record<string, number> } & SlaChoices)
  | ({ outcome: "sla_not_set"; feed_id: string } & SlaChoices);

// ---- phase 7.31b: contacts (ours or the provider's) and a feed's stakeholders
export type ContactBody = { name: string; email: string; organisation: string; side: SlaSide; user_id: string | null };
export type ContactT = ContactBody & { id: string; contact_id: string; version: number; created_at: string; decided_by: string };
export type ContactsAnswer = { outcome: "contacts_listed"; contacts: ContactT[]; users: string[] };
// ---- phase 7.39: teams (who an SLA level reaches)
export type TeamBody = { name: string; side: SlaSide; group_email: string | null; on_call: string | null; users: string[];
  contacts: string[] };
export type TeamT = TeamBody & { id: string; team_id: string; version: number; created_at: string; decided_by: string };
export type TeamsAnswer = { outcome: "teams_listed"; teams: TeamT[]; users: string[]; contacts: ContactT[] };
export type StakeholdersT = { id: string; feed_id: string; version: number; users: string[]; contacts: string[];
  decided_by: string; created_at: string };
export type SummarySentT = { go_live_id: string; channel: "inapp" | "external_pending"; user_id: string | null;
  contact_id: string | null; email: string | null; sent_at: string };
export type StakeholdersAnswer =
  | { outcome: "stakeholders_shown"; feed_id: string; current: StakeholdersT; versions: StakeholdersT[]; sent: SummarySentT[];
      contacts: ContactT[]; users: string[] }
  | { outcome: "stakeholders_not_set"; feed_id: string; contacts: ContactT[]; users: string[] };

// ---- phase 7.32a: the feeds a feed depends on, and its open wait (GET/POST /feeds/{id}/load-dependencies)
export type DependencyFeedT = { feed_id: string; code: string; name: string };
export type DependencyVersionT = { id: string; feed_id: string; version: number; created_at: string; decided_by: string;
  depends_on: DependencyFeedT[]; depends_on_jobs?: DependencyJobT[] }; // jobs: phase 7.41
export type OpenWaitT = { id: string; feed_id: string; business_date: string; waiting_on: DependencyFeedT[]; at: string;
  waiting_on_jobs?: DependencyJobT[] }; // phase 7.41
export type DependenciesAnswer = { outcome: "dependencies_shown"; feed_id: string; current: DependencyVersionT | null;
  versions: DependencyVersionT[]; dependents: DependencyFeedT[]; open_wait: OpenWaitT | null; choices: DependencyFeedT[];
  chain?: DependencyChainT | null; jobs?: JobLinkT[]; job_choices?: JobLinkT[] }; // jobs, job_choices: phase 7.41
// Phase 7.41: an external job a feed depends on; as a choice, its owner team and its report for the feed's business date now.
export type DependencyJobT = { job_id: string; code: string; name: string };
export type JobTodayT = "finished" | "failed" | "not_reported";
export type JobLinkT = DependencyJobT & { owner_team_id: string; owner_team: string; today: JobTodayT | null;
  at: string | null };
// ---- phase 7.41: the External jobs page (GET/POST /api/amaze/external-jobs, POST /api/amaze/external-jobs/{job_id})
export type ExternalJobEditT = { name: string; owner_team_id: string; description: string | null };
export type ExternalJobT = ExternalJobEditT & { id: string; job_id: string; code: string; version: number; created_at: string;
  decided_by: string };
export type ExternalJobRunT = { id: string; job_id: string; business_date: string; outcome: "finished" | "failed";
  reported_at: string; detail: string | null; created_at: string };
export type ExternalJobsAnswer = { outcome: "external_jobs_listed"; teams: { team_id: string; name: string }[];
  jobs: { job: ExternalJobT; owner_team: string; last_reports: ExternalJobRunT[] }[] };
// Phase 7.40, T4: each predecessor and successor's state on this feed's business date now; Runs before is saved on its own.
export type ChainStateT = "released" | "held" | "failed" | "running" | "waiting" | "not_yet_arrived";
export type ChainLinkT = DependencyFeedT & { state: ChainStateT; load_id: string | null; received_at: string | null };
export type DependencyChainT = { business_date: string; predecessors: ChainLinkT[]; successors: ChainLinkT[] };
export type SuccessorsSavedT = { outcome: "successors_saved"; feed_id: string; versions: DependencyVersionT[] };
// ---- phase 7.35: a drop-folder feed's file-name pattern (GET/POST /feeds/{id}/file-pattern)
export type FilePatternVersionT = { id: string; feed_id: string; version: number; created_at: string; decided_by: string;
  pattern: string | null };
export type FilePatternAnswer = { outcome: "file_pattern_shown"; feed_id: string; current: FilePatternVersionT | null;
  versions: FilePatternVersionT[]; not_matching: string[] };
export type FilePatternSavedT = { outcome: "file_pattern_saved"; version: FilePatternVersionT }
  | { outcome: "pattern_unchanged"; current: FilePatternVersionT | null };
// ---- phase 7.37a: a feed marked as a master source (GET/POST /feeds/{id}/master-source)
export type MasterSourceVersionT = { id: string; feed_id: string; version: number; created_at: string; decided_by: string;
  kind: "security_master" | null; provider: "bloomberg" | "refinitiv" | null }; // refinitiv: 7.37c
export type MasterSourceAnswer = { outcome: "master_source_shown"; feed_id: string; current: MasterSourceVersionT | null;
  versions: MasterSourceVersionT[] };
export type MasterSourceSavedT = { outcome: "master_source_saved"; version: MasterSourceVersionT }
  | { outcome: "master_source_unchanged"; current: MasterSourceVersionT | null };
// ---- phase 7.37a: the Masters page (GET /masters/securities, /masters/securities/{internal_id}); values as delivered
export type SecurityListedT = { internal_id: string; provider: string; provider_id: string; name: unknown; ticker: unknown;
  isin: string | null; security_type: unknown; country: unknown; in_latest_load: boolean;
  providers?: string; disagree?: boolean }; // 7.37c: "B", "R" or "B+R"; two providers hold different values
export type SecuritiesListedT = { outcome: "securities_listed"; total: number; securities: SecurityListedT[] };
export type FieldChangeT = { version: number; load_id: string; value: unknown; invalid_reason?: string | null };
export type FieldShownT = { mnemonic: string; description: string; value: unknown; load_id: string | null;
  history: FieldChangeT[] };
export type SectionShownT = { section: string; title: string; table: string; fields: FieldShownT[] };
export type SecurityShownT = { outcome: "security_shown"; internal_id: string; provider: string; provider_id: string;
  feed_id: string; feed_code: string; first_load_id: string; in_latest_load: boolean; sections: SectionShownT[];
  events: { event: string; load_id: string; at: string }[]; loads: { id: string; received_at: string | null }[];
  decisions?: { conflict_id: string; decision: string; decided_by: string; at: string; load_id: string }[];
  providers?: string[]; gold?: GoldSectionT[] }; // 7.37c
// ---- phase 7.37c: the gold copy (in SecurityShownT) and its rules (GET/POST /masters/gold-rules)
export type GoldChangeT = { value: unknown; provider: string; hierarchy_version: number; load_id: string; at: string };
export type GoldFieldT = { element: string; label: string; value: unknown; provider: string | null;
  values: Record<string, unknown>; disagree: boolean; history: GoldChangeT[] };
export type GoldSectionT = { section: string; title: string; fields: GoldFieldT[] };
export type GoldHierarchyT = { version: number; default_order: string[]; overrides: Record<string, string[]>;
  decided_by: string; created_at: string };
export type GoldRulesShownT = { outcome: "gold_rules_shown"; current: GoldHierarchyT; versions: GoldHierarchyT[];
  providers: string[] };
export type GoldRulesSavedT = { outcome: "gold_rules_saved"; version: GoldHierarchyT; gold: number }
  | { outcome: "gold_rules_unchanged"; current: GoldHierarchyT };
// ---- phase 7.37b: match conflicts (GET /masters/conflicts, POST /masters/conflicts/{id}/decision)
export type ConflictPointedT = { step: string; identifiers: Record<string, string>; internal_ids: string[] };
export type ConflictT = { id: string; created_at: string; load_id: string; feed_id: string; row_number: number;
  provider?: string; /* 7.37c */ provider_id: string; record: Record<string, unknown>; pointed: ConflictPointedT[];
  options: { internal_id: string; name: unknown }[]; new_allowed: boolean;
  decision: { decision: "same_as" | "new_security"; internal_id: string; decided_by: string; at: string } | null };
export type ConflictsListedT = { outcome: "conflicts_listed"; open: number; conflicts: ConflictT[] };
export type ConflictDecidedT = { outcome: "conflict_decided"; conflict_id: string; decision: "same_as" | "new_security";
  internal_id: string; versions: number };
export type WaitingOnDependencyT = { outcome: "waiting_on_dependency"; feed_id: string; business_date: string;
  waiting_on: DependencyFeedT[]; since: string | null; message: string };
export type SlaChecked = { outcome: "sla_checked"; now: string; feeds: number; opened: number; sent: number; closed: number;
                           arrived_not_loaded: number };

// ---- phase 7.15: reports (numbers counted by code; the narrative is separate) and the audit view
export type ReportRowT = { id: string; created_at: string; kind: "daily" | "monthly"; subject_id: string;
  subject_role: "data_owner" | "data_steward" | "exception_manager"; period_start: string; period_end: string; version: number;
  narrative_status: "written" | "refused" | "none"; generated_by: string };
export type PatternEvidence = { load_id: string; received_on: string; provider_date: string | null; flagged_rows: number };
export type ReportPattern = { feed_id: string; feed_code: string; rule_key: string; dimension: "weekday" | "day_of_month" | "provider_date";
  value: string; failing_loads: number; loads_in_window: number; evidence: PatternEvidence[] };
export type ReportFeed = { feed_id: string; feed_code: string; loads: number; released: number; held: number; failed: number;
  quarantined: number; rows: number; flagged_rows: number; waived_rows: number; average_trust_score: string | null; open_now: number;
  waiting_for_owner: number; resolved_by_agent: number; resolved_by_hand: number; waivers: number; referred_groups: number;
  reruns_released: number; reruns_still_held: number; drift_events: number; patterns: number };
export type ReportNumbers = {
  subject_id: string; subject_role: string; period: { kind: string; start: string; end: string };
  totals: { feeds: number; loads: number; released: number; held: number; failed: number; quarantined: number; rows: number;
    flagged_rows: number; waived_rows: number; average_trust_score: string | null };
  feeds: ReportFeed[];
  exceptions: { open_now: number; waiting_for_owner: number; resolved_by_agent: number; resolved_by_hand: number };
  waivers: number; reruns: { released: number; still_held: number }; drift_events: number; patterns: ReportPattern[];
  always_failing?: { feed_id: string; feed_code: string; rule_key: string; failing_loads: number; first_on: string;
    last_on: string }[]; // phase 7.16: absent in a report stored before it
  referred_groups: { feed_id: string; feed_code: string; rule_key: string; pattern: string; load_id: string; reason: string;
    decided_by: string; referred_at: string }[];
  decisions: { approved: number; rejected: number; by_kind: Record<string, number> } | null;
  defects?: { raised: number; closed: number; open_at_end: number; overdue_at_end: number; by_severity: Record<string, number> } | null;
  usage?: { queries: number; downloads: number; users: number; rows_delivered: number;
    by_product: { product_code: string; queries: number; downloads: number; users: number; rows_delivered: number }[] } | null; // phase 7.27
};
export type ReportT = ReportRowT & { numbers: ReportNumbers; numbers_sha256: string; narrative: string | null;
  narrative_note: string | null; narrative_log_id: string | null };
export const getReports = (devUser: string) => apiGet<ReportRowT[]>("/api/amaze/reports", devUser);
export const getReport = (id: string, devUser: string) => apiGet<ReportT>(`/api/amaze/reports/${id}`, devUser);
// phase 7.16: today so far, counted like a report and never stored
export const getReportPreview = (role: string, devUser: string) =>
  apiGet<ReportNumbers>(`/api/amaze/reports/preview?role=${role}`, devUser);
export const makeReport = (body: { kind: string; period_start: string; role: string; subject_id?: string }, devUser: string) =>
  apiPost<{ result: { outcome: string; report_id: string; version: number; reason?: string; figure?: string | null } }>(
    "/api/amaze/reports", body, devUser);

export type AuditRowT = { at: string; kind: "decision" | "rerun" | "erasure" | "upload" | "schedule" | "defect" | "query"; feed_id: string | null;
  feed_code: string | null; who: string | null; role: string | null;
  decision: "approved" | "rejected" | "started" | "erased" | "uploaded" | "set" | "changed"
    | "raised" | "assigned" | "moved" | "severity" | "reopened" // the five: a defect's events (phase 7.25)
    | "downloaded"; // a consumer's CSV or Excel file (phase 7.27)
  item: string; summary: string;
  by: "agent" | "manual" | "rule" | "system"; agent: string | null; code_version: number | null; waiver: boolean;
  rerun_of: string | null; note: string | null; proposal_id: string | null; load_id: string | null;
  upload_id?: string | null }; // phase 7.19: a glossary upload
export type AuditViewT = { month: string; count: number; truncated: boolean; rows: AuditRowT[] };

// Phase 7.18: GET /api/amaze/settings, read only.
export type AgentSettingT = { name: string; autonomy: string; approver_roles: string[]; provider: string; external: boolean };
export type AgentSettingsT = { llm_provider: string; external_agent_provider: string; external_agent_for: string;
  external_agent_set: boolean; external_agent_known: boolean; external_agent_active: boolean; agents: AgentSettingT[] };
const auditQuery = (month: string, feed: string, person: string) =>
  `month=${month}${feed ? `&feed=${feed}` : ""}${person ? `&person=${encodeURIComponent(person)}` : ""}`;
export const getAudit = (month: string, feed: string, person: string, devUser: string) =>
  apiGet<AuditViewT>(`/api/amaze/audit?${auditQuery(month, feed, person)}`, devUser);
export async function getAuditCsv(month: string, feed: string, person: string, devUser: string): Promise<string> {
  const response = await fetch(`/api/amaze/audit.csv?${auditQuery(month, feed, person)}`,
    { headers: { Accept: "text/csv", "X-Dev-User": devUser } });
  if (!response.ok) throw new ApiError(response.status, `The CSV returned HTTP ${response.status}`);
  return response.text();
}
export type RerunResult = { outcome: string; load_id: string; reason?: string; detail?: string | null; status?: string;
  trust_score?: string; previous_score?: string | null; waived_rows?: number; open_groups?: number;
  message?: string }; // phase 7.32a: waiting_on_dependency's words
export const decideExceptionGroups = (loadId: string, body: { group_keys: string[]; decision: "approved" | "rejected";
  note?: string }, devUser: string) =>
  apiPost<{ result: { outcome: string; decided?: { group_key: string; state: string }[] }; exceptions: LoadExceptions }>(
    `/api/amaze/loads/${loadId}/exceptions/decision`, body, devUser);
export const rerunHeldLoad = (loadId: string, reason: string, devUser: string) =>
  apiPost<{ result: RerunResult }>(`/api/amaze/loads/${loadId}/rerun`, { reason }, devUser);
export const proposeExceptionFixes =(loadId: string, devUser: string) =>
  apiPost<{ result: { outcome: string; proposal_ids?: string[]; no_fix: { group_key: string; reason: string }[] }; exceptions: LoadExceptions }>(
    `/api/amaze/loads/${loadId}/exceptions/propose`, {}, devUser);
export const addExceptionFix = (loadId: string, body: { group_key: string; action: string; reason: string;
  steps?: Record<string, unknown>[] }, devUser: string) =>
  apiPost<{ exceptions: LoadExceptions }>(`/api/amaze/loads/${loadId}/exceptions/fixes`, body, devUser);

// ---- phase 4: one feed's page and the steps 02 to 04

export type FileColumn = { name: string; type: string; null_count: number; null_rate: number | null; distinct_count: number };
export type ItemCoverage = {
  item: string; kind: "element" | "term"; declared: boolean; column: string | null; in_file: boolean | null;
  null_rate: number | null; distinct_count: number | null;
};
export type RequirementCoverage = { requirement_id: string; items: ItemCoverage[]; missing: string[] };
export type Conditions = { licence: string; permitted_use: string; redistribution: string; external_approvals: string[] };
export type FeedProfile = {
  id: string; created_at: string; version: number; outcome: "profiled" | "spec_only_low_confidence";
  fetch_id: string; // the file it profiled (phase 7.5, P6)
  row_count: number | null; columns: FileColumn[]; coverage: RequirementCoverage[];
  spec: { source_code: string; columns: Record<string, string> }; detail: string | null; engine: string; profiled_by: string;
};
export type FeedSignoff = {
  id: string; created_at: string; version: number; profile_id: string; outcome: SignoffOutcome;
  gaps: string[]; reasons: string[]; signed_off_by: string;
};
export type SignoffOutcome = "meets" | "meets_with_gaps" | "rejected";
export type ProfileErasureT = { id: string; at: string; by: string; reason: string; erased_versions: number[];
  erased_count: number; kept_count: number };
// Phase 7.21: when a feed is expected. kind one_time has no frequency, weekday, day or time.
export type ScheduleBody = {
  kind: "recurring" | "one_time"; frequency?: "daily" | "business_days" | "weekly" | "monthly" | null; weekday?: number | null;
  day_of_month?: string | null; expected_time?: string | null; grace_minutes?: number; timezone?: string; notify_owner?: boolean;
  note?: string | null;
};
export type FeedScheduleT = ScheduleBody & {
  id: string; feed_id: string; version: number; created_at: string; decided_by: string;
  grace_minutes: number; timezone: string; notify_owner: boolean;
};
// Phase 7.21, T3/T4: expected against actual deliveries (GET /api/amaze/feeds/{id}/deliveries).
export type DeliveryStatus = "on_time" | "late" | "missing" | "resent_quarantined" | "held" | "awaited";
export type DeliveryRowT = {
  due_at: string; schedule_version: number; grace_minutes: number; status: DeliveryStatus;
  timing: "on_time" | "late" | "missing" | "awaited";
  result: "released" | "held" | "quarantined" | "failed" | "loaded" | "received" | "abandoned" | null;
  load_id: string | null; received_at: string | null; late_minutes: number | null; minutes_from_due: number | null;
  rows: number | null;
};
export type DeliveryFigures = {
  expected: number; on_time: number; late: number; missing: number; on_time_pct: number | null;
  mean_late_minutes: number | null; streak: number; next_expected: string | null; unexpected: number;
};
export type UnexpectedDeliveryT = { load_id: string; received_at: string; status: string;
                                    reason: "no_delivery_was_due" | "second_delivery_for_one_due" };
export type DeliveriesShown = {
  outcome: "deliveries_shown"; feed_id: string; window: "30" | "90" | "all"; schedule: FeedScheduleT;
  live_since: string | null; now: string; start: string; rows: DeliveryRowT[]; unexpected: UnexpectedDeliveryT[];
  figures: DeliveryFigures;
};
export type OneTimeShown = {
  outcome: "one_time_shown"; feed_id: string; label: "One-time load"; schedule: FeedScheduleT;
  loads: { load_id: string; received_at: string; status: string; purpose: string; rows: number | null }[];
};
export type ScheduleNotSetAnswer = { outcome: "schedule_not_set"; feed_id: string };
export type DeliveriesAnswer = DeliveriesShown | OneTimeShown | ScheduleNotSetAnswer;
export type DeliveriesOverviewT = {
  outcome: "deliveries_overview"; window: "30";
  feeds: { feed_id: string; code: string; name: string; schedule: string; expected: number; on_time: number; late: number;
           missing: number; on_time_pct: number | null; streak: number }[];
  one_time: number; not_set: number;
};

export type ScheduleView = { current: FeedScheduleT | null; versions: FeedScheduleT[] };
export type ScheduleAnswer = { outcome: "schedule_set" | "schedule_unchanged"; schedule: FeedScheduleT };

export type FeedPage = {
  schedule?: FeedScheduleT | null; // phase 7.21: the version in force; null is "Schedule not set"
  schedules?: FeedScheduleT[]; // every version, oldest first
  feed: Feed & { source_code: string | null };
  source: { code: string; name: string; provider: string; conditions: Conditions } | null;
  requirements: { id: string; title: string; status: string; requester_id: string; basis: string | null;
                  raised_at: string; accepted_conditions: Conditions | null }[]; // raised_at: phase 7.5, P7
  last_file: { id: string; outcome: string; created_at: string; blob_ref: string | null; detail: string | null } | null;
  profile: FeedProfile | null;
  not_loaded?: { ignored: string[]; waiting_for_glossary: string[]; on_hold?: string[] }; // 7.22: by name
  pending_holds?: string[]; // 7.30: columns on hold, a decision still to make
  undeclared_columns: string[];
  missing_columns: string[];
  profiles: { version: number; outcome: string; at: string; id?: string | null; keep_reason?: string | null }[]; // 7.16: keep_reason
  erasures?: ProfileErasureT[]; // phase 7.16: the recorded erases of profiling history, oldest first
  summary: { proposal_id: string; summary: string; recommended_outcome: SignoffOutcome; gaps: string[];
             reasons: string[] } | null;
  summary_status: string | null;
  signoffs: FeedSignoff[];
  registration: { owner_id: string; licence: string; permitted_use: string; redistribution: string;
                  visibility: "open" | "restricted"; registered_by: string; created_at: string } | null;
  next_action: "profile" | "summarise" | "sign_off" | "register" | null;
  todo_actions?: { proposal_id: string; action: string; columns: string[]; reason: string }[]; // phase 7.12, T1
  glossary_run: GlossaryRun | null; // phase 5: the latest
  columns: ColumnMapping[]; // phase 5: a registered feed's mapping table
  rules: RulesOnPage; // phase 6
  go_live: GoLiveOnPage;
  loads: LoadOnPage[]; // the latest 10, newest first
  product: { code: string; name: string; visibility: "open" | "restricted"; owner_id: string; created_at: string } | null;
  parked_columns: string[]; // phase 7: new columns step 12 found, not mapped yet
  coverage_titles: Record<string, string>; // phase 7.5, P11: requirement id -> title, for every coverage card
  // phase 7.28b: the facts behind the "!" marks (read only)
  pending_glossary?: { proposal_id: string; column: string; required_approver_roles: string[]; decisions: Decision[] }[];
  stored_file_waiting?: boolean; // a file in the drop folder is newer than the feed's latest fetch
  exception_waits?: ExceptionWaitT[]; // across every held load of the feed
  open_defects_by_assignee?: Record<string, number>; // the feed's open defects, per person
};
// `groups` exception groups wait for `role`; `person` is the one who may take a data owner's step; `decided_by` decided its earlier steps.
export type ExceptionWaitT = { role: string; person: string | null; decided_by: string[]; groups: number };

// Phase 7.5: a registry row (P4) and one person's display name (GET /api/amaze/people, P3 and P8).
export type FeedRow = Feed & { source_name: string | null };
export type Person = { id: string; display_name: string };

// ---- phase 7: steps 12, 15 and 20, and the inbox
export type ArrivalOutcome = "on_time_complete" | "resent_quarantined" | "additive_parked" | "breaking_held";
export type Certification = {
  rows: number; flagged_rows: number; trust_score: string; threshold: string;
  outcome: "released" | "held_consumers_warned"; warned: string[];
  waived_rows?: number; waived_counts?: Record<string, number>;  // 7.14: counted as unflagged, shown apart
};
export type Notification = { id: string; created_at: string; subject: string; body: string; link: string | null;
                             read_at: string | null };

// ---- phase 6: steps 09, 11 and 13

export type Delivery = { label: string; rows: number; flagged: number; excluded: string | null };
export type Backtest = {
  status: "ran" | "not_back_tested"; total_rows: number; flagged_rows: number; share: number | null;
  deliveries: Delivery[];
};
export type RuleOnPage = {
  id: string; rule_key: string; version: number; description: string; sql: string; proposal_id: string;
  created_at: string; backtest: Backtest | null;
};
export type PendingRule = {
  id: string; status: "pending" | "approved" | "rejected"; created_at: string;
  payload: { rule_key: string; sql: string; description: string; element_keys: string[]; template: string | null;
             backtest: Backtest };
  required_approver_roles: string[]; decisions: Decision[];
};
export type RulesOnPage = { current: RuleOnPage[]; pending: PendingRule[]; rejected_keys: string[] };
export type GoLive = {
  id: string; created_at: string; feed_id: string; version: number; proposal_id: string; approved_by: string;
  mapping_ids: string[]; rule_ids: string[]; test_load_id: string; hypercare_until: string;
};
export type SummaryOnPage = {
  id: string; status: "pending" | "approved" | "rejected"; created_at: string;
  payload: { summary: string; highlights: string[]; risks: string[]; unmapped_columns: string[];
             rejected_glossary: { source_field: string; note: string | null }[] };
  required_approver_roles: string[]; decisions: Decision[];
};
export type GoLiveOnPage = { latest: GoLive | null; hypercare_active: boolean; pending_summary: SummaryOnPage | null };
export type LoadStageRow = {
  stage: "raw" | "curated" | "validated" | "standard"; outcome: "stage_completed" | "failed_rolled_back";
  rows_in: number; rows_out: number; detail: Record<string, unknown>;
};
export type LoadOnPage = {
  id: string; purpose: "go_live_test" | "scheduled"; status: string; received_at: string; finished_at: string | null;
  failed_stage: string | null; failure: string | null; go_live_id: string | null; stages: LoadStageRow[];
  arrival_outcome: ArrivalOutcome | null;
  arrival_detail: { reason?: string | null; columns?: string[]; missing?: string[]; added?: string[];
                    same_as?: string; not_parked?: string } | null;
  certification: Certification | null;
  rerun_of_load_id?: string | null; rerun_reason?: string | null;  // 7.14: a rerun of a held load's file, and why
  rule_errors?: { load_id: string; rule_key: string; error: string; at: string }[];  // 7.33b: held by a rule that could not run
  as_of_date?: string | null;  // 7.35: the date in the file name the feed's pattern took
};
export type ReturnedRule = {
  rule_key: string; sql: string; description: string; share: number; flagged_rows: number; total_rows: number;
};
export type RefusedRule = { rule_key: string; sql: string; reason: string };
export type Owner = { id: string; display_name: string };

// ---- phase 5: steps 05 and 06

export type GlossaryRun = {
  id: string; created_at: string; feed_id: string; reason: "registered" | "requested" | "sent_back";
  columns: string[]; requested_by: string; status: "queued" | "running" | "done" | "failed"; attempt: number;
  started_at: string | null; finished_at: string | null; results: Record<string, string> | null; error: string | null;
};
export type RunOnBanner = {
  id: string; feed_id: string; feed_code: string; feed_name: string; status: string; reason: string; attempt: number;
  created_at: string; finished_at: string | null; error: string | null; counts: Record<string, number>;
};
export type RunsBanner = { active: RunOnBanner[]; finished: RunOnBanner[]; waiting_proposals: number };

export type Mapping = { id: string; created_at: string; feed_id: string; source_field: string; element_key: string;
                        version: number; proposal_id: string };
export type ColumnMapping = {
  name: string; type: string | null; source_says: string | null; mapped_to: string | null; mapped_version: number | null;
  pending: { proposal_id: string; candidates: string[]; recommended: string | null; reason: string;
             origin?: "agent" | "manual"; requested_by?: string | null } | null; // 7.28b: who asked (a person's request, or the agent)
  why_none: "with_glossary_builder" | "rejected_by_glossary_owner" | "type_does_not_fit" | null;
  versions: Mapping[];
};
export type ElementDraft = { key: string; name: string; domain: string; data_type: string; definition: string;
                             aliases: string[] };
export type ElementOption = { kind: "new_element" | "alias"; key: string; alias: string | null; element: ElementDraft | null };
export type Decision = { id: string; created_at: string; step: number; role: string; decided_by: string;
                         decision: "approved" | "rejected"; note: string | null };
export type ConfigProposal = {
  id: string; kind: "glossary_element" | "mapping"; status: "pending" | "approved" | "rejected"; created_at: string;
  decided_at: string | null; feed_id: string; feed_code: string; feed_name: string; feed_deleted?: boolean; column: string;
  // glossary_element: outcome, options, recommended (an index), clashes; mapping: candidates, recommended (a key)
  payload: { outcome?: "proposed" | "duplicate_alias" | "conflict_to_owner"; options?: ElementOption[];
             recommended: number | string | null; clashes?: string[]; candidates?: string[]; column_type?: string | null };
  reason: string; required_approver_roles: string[]; decisions: Decision[];
};

// One decision on a glossary or mapping proposal. choice: an option index (glossary) or an element key (mapping).
export function decideProposal(id: string, decision: "approved" | "rejected", choice: number | string | null,
                               note: string | null, devUser: string): Promise<{ proposal: ConfigProposal }> {
  return apiPost(`/api/amaze/proposals/${id}/decision`, { decision, choice, note: note || null }, devUser);
}

export function words(value: string): string {
  return value.replaceAll("_", " ");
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

export async function apiPost<T>(path: string, body: unknown, devUser: string): Promise<T> {
  const response = await fetch(path, {
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/json", "X-Dev-User": devUser },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw await failure(path, response);
  return (await response.json()) as T;
}

// ---- phase 7.16: the recorded erase of a feed's old profiles (amaze_erase_profiles(), the only path)
export type ProfileErased = { outcome: "profiles_erased"; erasure_id: string; feed_id: string; erased_versions: number[];
  kept: { id: string; version: number; reason: string }[] };
export type NothingToErase = { outcome: "nothing_to_erase"; kept: { id: string; version: number; reason: string }[]; detail: string };
export const eraseProfiles = (feedId: string, beforeVersion: number, reason: string, devUser: string) =>
  apiPost<{ result: ProfileErased | NothingToErase; feed: FeedPage }>(
    `/api/amaze/feeds/${feedId}/profiles/erase`, { before_version: beforeVersion, reason }, devUser);

export type ProfileAgainResult = { outcome: "profiled_again"; profile: { version: number } }
  | { outcome: "profile_differs"; added: string[]; missing: string[]; detail: string };
export const profileAgain = (feedId: string, devUser: string) =>
  apiPost<{ result: ProfileAgainResult; feed: FeedPage }>(`/api/amaze/feeds/${feedId}/profile-again`, {}, devUser);

// ---- phase 7.9: pause, resume and delete of a feed
export const pauseFeed = (feedId: string, reason: string, devUser: string) =>
  apiPost<{ result: { outcome: "paused" }; feed: FeedPage }>(`/api/amaze/feeds/${feedId}/pause`, { reason }, devUser);
export const resumeFeed = (feedId: string, reason: string, devUser: string) =>
  apiPost<{ result: { outcome: "resumed" }; feed: FeedPage }>(`/api/amaze/feeds/${feedId}/resume`, { reason }, devUser);
export type FeedDeleted = {
  outcome: "deleted"; feed_id: string; code: string; rows_deleted: Record<string, number>; blobs_deleted: number;
  blobs_failed: number; requirements_reset: number; notified: number;
};
export async function deleteFeed(feedId: string, reason: string, confirmCode: string, devUser: string): Promise<FeedDeleted> {
  const path = `/api/amaze/feeds/${feedId}`;
  const response = await fetch(path, {
    method: "DELETE",
    headers: { Accept: "application/json", "Content-Type": "application/json", "X-Dev-User": devUser },
    body: JSON.stringify({ reason, confirm_code: confirmCode }),
  });
  if (!response.ok) throw await failure(path, response);
  return (await response.json()) as FeedDeleted;
}
export type FeedDeletion = {
  id: string; at: string; feed_id: string; code: string; name: string; by: string; reason: string;
  rows_deleted: Record<string, number>;
};

// ---- phase 7.8, task 2.5: a file uploaded straight to a new feed (POST /api/amaze/uploads...)

export type InspectedUpload = {
  outcome: "inspected"; upload_id: string; filename: string; format: "csv" | "xlsx" | "pdf"; sheets: string[];
  sheet: string | null; header_row: number; encoding: string | null; delimiter: string | null; columns: string[];
  row_count: number; preview: (string | null)[][]; skipped: Record<string, number>;
};
export type NeedsImageExtraction = { outcome: "needs_image_extraction"; upload_id: string; pages: number[] };
export type UploadRefusal = {
  outcome: "too_large" | "unsupported_format" | "not_a_table"; detail: string; upload_id?: string | null;
};
export type UploadAnswer = InspectedUpload | NeedsImageExtraction | UploadRefusal;
export type UploadedFeed = {
  outcome: "uploaded"; feed_id: string; feed_code: string; fetch_id: string; row_count: number; columns: string[];
  onboarding_id?: string; // the workspace session the confirm started (task 5.4)
};
export type UploadConditions = { licence?: string; permitted_use?: string; redistribution?: string; description?: string };
export type ReadOptions = { sheet?: string | null; header_row?: number | null };

const REFUSALS = ["too_large", "unsupported_format", "not_a_table"];

// The API answers a refused file with 413 or 422 and the outcome in the body: that is an answer, not a failure.
async function uploadAnswer(path: string, response: Response): Promise<UploadAnswer> {
  if (response.ok) return (await response.json()) as UploadAnswer;
  if (response.status === 413 || response.status === 422) {
    const body = (await response.clone().json().catch(() => null)) as { outcome?: string } | null;
    if (body && typeof body.outcome === "string" && REFUSALS.includes(body.outcome)) return body as UploadRefusal;
  }
  throw await failure(path, response);
}

// The file goes up as the raw body; the first read may name a sheet and a header row.
export async function uploadFile(file: File, devUser: string, opts: ReadOptions = {}): Promise<UploadAnswer> {
  const query = new URLSearchParams({ filename: file.name });
  if (opts.sheet) query.set("sheet", opts.sheet);
  if (opts.header_row) query.set("header_row", String(opts.header_row));
  const path = `/api/amaze/uploads?${query.toString().replaceAll("+", "%20")}`;
  const response = await fetch(path, {
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/octet-stream", "X-Dev-User": devUser },
    body: file,
  });
  return uploadAnswer(path, response);
}

// A new file of an uploaded feed, written into its drop folder (it loads nothing; the first load step does).
export async function uploadFeedFile(feedId: string, file: File, devUser: string): Promise<{ stored_as: string }> {
  const path = `/api/amaze/feeds/${feedId}/files?filename=${encodeURIComponent(file.name)}`;
  const response = await fetch(path, {
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/octet-stream", "X-Dev-User": devUser },
    body: file,
  });
  if (!response.ok) throw await failure(path, response);
  return (await response.json()) as { stored_as: string };
}

// The stored original, read again with another sheet or header row.
export async function reinspect(uploadId: string, filename: string, devUser: string, opts: ReadOptions): Promise<UploadAnswer> {
  const path = `/api/amaze/uploads/${uploadId}/inspect`;
  const response = await fetch(path, {
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/json", "X-Dev-User": devUser },
    body: JSON.stringify({ filename, sheet: opts.sheet ?? null, header_row: opts.header_row ?? null }),
  });
  return uploadAnswer(path, response);
}

// phase 7.23, T6: does this data already exist? Never blocks; the answer goes with the confirm when a person goes on.
export type OverlapAnswer =
  | { outcome: "overlap_found"; same_file: { feed_id: string; feed_code: string; received_at: string | null }[];
      feeds: { feed_id: string; feed_code: string; feed_name: string; product_code: string | null; product_name: string | null;
               percent: number; matched_count: number; column_count: number;
               matched: { column: string; element_key: string; element_name: string }[] }[] }
  | { outcome: "no_overlap" };
export type OverlapChoice = { choice: "continue"; feeds: string[]; percent: number | null; same_file: string[] };
export async function getOverlap(uploadId: string, filename: string, devUser: string, opts: ReadOptions): Promise<OverlapAnswer> {
  return apiPost<OverlapAnswer>(`/api/amaze/uploads/${uploadId}/overlap`,
                                { filename, sheet: opts.sheet ?? null, header_row: opts.header_row ?? null }, devUser);
}

// Creates the feed. A 409 (feed code taken) throws an ApiError; a table that no longer reads is a refusal answer.
export async function confirmUpload(uploadId: string, devUser: string, body: {
  filename: string; feed_code: string; feed_name: string; schedule: ScheduleBody; overlap?: OverlapChoice } & ReadOptions & UploadConditions
): Promise<UploadedFeed | UploadRefusal> {
  const path = `/api/amaze/uploads/${uploadId}/confirm`;
  const response = await fetch(path, {
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/json", "X-Dev-User": devUser },
    body: JSON.stringify(body),
  });
  const answer = await uploadAnswer(path, response);
  return answer as UploadedFeed | UploadRefusal;
}

// ---- phase 7.8, task 7.2: the onboarding workspace (/api/amaze/onboardings)

// phase 7.22: mapping first; "glossary" is shown as "Glossary requests"
// phase 7.31b: "schedule" is shown as "Schedule & SLA" (an onboarding made before it has no such step)
export const ONBOARDING_STEPS = ["upload", "profile", "mapping", "glossary", "transformations", "rules", "schedule", "go_live",
                                 "first_load", "product_ready"] as const;
export type StepName = (typeof ONBOARDING_STEPS)[number];
export type StepState = "waiting" | "agent_working" | "needs_decision" | "ready" | "done" | "stale" | "failed";

export type OnboardingRow = {
  id: string; feed_id: string; feed_code: string; feed_name: string; current_step: StepName;
  step_states: Record<string, StepState>; status: "active" | "done" | "rejected"; created_by: string; created_at: string;
  updated_at: string; model_calls: number; model_call_cap: number;
};
export type OnboardingItem = {
  proposal_id: string; kind: string; column: string | null; summary: string; status: string; confidence: number | null;
  pre_accepted: boolean; needs_decision: boolean; waiting_for: string | null; edited: boolean; edited_by: string | null;
  edited_from: string | null; reason: string | null; payload: Record<string, unknown>;
  accepted_by?: string | null; // 7.36d: the person who accepted it; null when its confidence pre-accepted it
  origin?: "agent" | "manual"; author?: string | null; // a manual item (T7) has an author and no model call
  decided_by: string | null; decided_at: string | null; // the latest approval decision; null while pending
};
// T2: GET /api/amaze/feeds/{id}/completion, and `inputs.completion` at go-live
export type Completion = {
  feed_id: string; columns_in_file: number; ready_for_go_live: boolean; words: string[];
  mappings: { done: number; pending: number; excluded: number; undecided: number;
              mapped_columns: { column: string; element_key: string; no_rules_yet?: boolean }[]; excluded_columns: string[];
              waiting_for_glossary?: string[]; on_hold?: string[] }; // 7.22: requested, not loaded yet; 7.30: held
  transformations: { current: { column: string; steps: string[] }[]; pending: number };
  rules: { current: { rule_key: string; description: string; backtest_status: string; flagged_rows: number | null;
                      total_rows: number | null; made_by: string }[]; pending: number };
  actions: { by_agent: number; by_person: number; rejected: number; pending: number };
  items: { agent: number; manual: number; manual_by_kind: Record<string, number>; agent_by_kind: Record<string, number> };
};
// 7.32b: another feed's element a rule reads, as the table ref_<feed_code>_<element_key> (its latest released load).
export type RuleReference = { feed_code: string; element_key: string };
export const referenceTable = (r: RuleReference) => `ref_${r.feed_code}_${r.element_key}`;
// A rule the rules step offers a person to pick instead of writing SQL (T7); exists_in_feed carries its references.
export type RuleTemplate = { template: string; rule_key: string; description: string; sql: string; element_keys: string[];
                             references?: RuleReference[] };
// What a person types to add an item at a stage (core/domain/manual.py); the API answers 409 or 422 with a message.
export type ManualItemBody =
  | { kind: "glossary_element"; source_field: string; reason: string;
      option: { kind: "new_element"; key: string; element: Record<string, unknown> } | { kind: "alias"; key: string; alias: string } }
  | { kind: "mapping"; source_field: string; reason: string; element_key?: string; excluded?: boolean }
  | { kind: "transformation"; source_field: string; reason: string; steps: Record<string, unknown>[] }
  | { kind: "rule"; template?: string; rule_key?: string; sql?: string; description?: string; element_keys?: string[];
      references?: RuleReference[]; spec?: RuleSpec; built_from?: string } // 7.38: spec + built_from, no sql
  | { kind: "review_summary"; note: string }
  | { kind: "profile_action"; action: string; columns: string[]; reason: string; params?: Record<string, string> };
export type AgentNote = {
  proposal_id: string; agent: string; provider: string; model: string; model_version: string; prompt_id: string;
  prompt_version: string; latency_ms: number; input_ref: string; reasoning: string | null;
};
export type OnboardingJob = {
  id: string; session_id: string; step: StepName; status: "queued" | "running" | "done" | "failed" | "discarded";
  error: string | null;
};
export type StepView = { name: StepName; state: StepState; detail: string | null };
export type ProfileIssue = {
  kind: "duplicate_key" | "placeholder_only" | "placeholders" | "date_as_text" | "all_empty" | "constant"
    | "repeated_column" | "length_outlier" | "no_identifier"; // 7.42, 7.42c
  columns: string[]; count: number; detail: string;
};
export type InputFact = { label: string; value: string };
// "Inputs it saw": counts, names and flags from the database; never a sample value.
export type RuleFlags = { rule_key: string; flagged_rows: number; total_rows: number; sample_rows: number[] };
export type LoadBreakdown = {
  load_id: string; status: string; rows: number; flagged_rows: number; trust_score: string | null; threshold: string;
  below_threshold: boolean; rules: RuleFlags[]; next_action: string;
};
export type ExpectedScore = { rows: number; flagged_rows: number; trust_score: string; threshold: string; below_threshold: boolean };
export type StepInputs = {
  row_count: number | null; column_count: number | null; columns: string[]; issues: ProfileIssue[];
  key_columns: string[]; duplicate_key_count: number | null; candidate_counts: Record<string, number>;
  facts: InputFact[];
  load_summary?: string | null; // first load: one sentence about the latest scheduled load
  load_breakdown?: LoadBreakdown | null; // first load: per rule, the score and the next action (computed)
  expected_score?: ExpectedScore | null; // go-live: the score the test load predicts (computed)
  rule_templates?: RuleTemplate[]; // rules step: templates a person may pick (T7)
  rule_references?: RuleReference[]; // rules step (7.32b): the other feeds' data a rule of one's own may read
  completion?: Completion | null; // go-live: the completion report (T2), read only
  not_set?: string[]; // Schedule & SLA (7.31b): the parts not set yet
};
export type KeyPolicy = { policy: "hold" | "keep_last" | "flag"; key_columns: string[]; reason: string };
export type Visibility = "open" | "restricted";
// phase 7.22: a column no glossary element fits; what a person chose for it (state) is derived by the API
export type CannotMapColumn = { column: string; reason: string; state: "undecided" | "ignored" | "requested" | "held";
                                glossary_status: string | null };
export type Workspace = {
  session: { id: string; feed_id: string; current_step: StepName; step_states: Record<string, StepState>;
             status: "active" | "done" | "rejected"; updated_at: string; model_calls: number };
  rejected_reason?: string | null; // 7.36d
  feed_code: string; steps: StepView[]; current_step: StepName; viewed_step: StepName; visibility: Visibility | null;
  inputs: StepInputs | null; items: OnboardingItem[]; job: OnboardingJob | null;
  progress: string | null; agent_notes: AgentNote[]; key_policy: KeyPolicy | null;
  model_calls: number; model_call_cap: number; can_approve: boolean; blocked_by: string | null;
  cannot_map: CannotMapColumn[];
};
export type StepAdvance = { moved: boolean; current_step: StepName; approved: string[]; waiting_for: string | null };
export type TimelineEntry = {
  at: string; kind: "event" | "proposal" | "edit" | "approval"; actor: string; step: string | null; title: string;
  proposal_id: string | null; detail: Record<string, unknown>;
};

// Approve & next refused: these items need a person's decision first (HTTP 409 decision_needed).
export class DecisionNeeded extends Error {
  items: OnboardingItem[];
  constructor(message: string, items: OnboardingItem[]) {
    super(message);
    this.items = items;
  }
}

const ONBOARDINGS = "/api/amaze/onboardings";

export const getOnboardings = (devUser: string) => apiGet<OnboardingRow[]>(ONBOARDINGS, devUser);
// step: view another step than the current one, read only (the API answers its items, notes and inputs)
export const getWorkspace = (id: string, devUser: string, step?: StepName) =>
  apiGet<Workspace>(step ? `${ONBOARDINGS}/${id}?step=${step}` : `${ONBOARDINGS}/${id}`, devUser);
export const getTimeline = (id: string, devUser: string) => apiGet<TimelineEntry[]>(`${ONBOARDINGS}/${id}/timeline`, devUser);
export const enterStep = (id: string, step: StepName, devUser: string) =>
  apiPost<Workspace>(`${ONBOARDINGS}/${id}/steps/${step}/enter`, {}, devUser);
export const goBack = (id: string, toStep: StepName, devUser: string) =>
  apiPost<Workspace>(`${ONBOARDINGS}/${id}/back`, { to_step: toStep }, devUser);
// choice: a glossary conflict's option index, or a mapping tie's element key; none: the recommended one
export const decideItem = (id: string, proposalId: string, decision: "approved" | "rejected", devUser: string,
                           choice?: number | string, note?: string) =>
  apiPost<{ workspace: Workspace }>(`${ONBOARDINGS}/${id}/items/${proposalId}/decision`,
                                    { decision, ...(choice === undefined ? {} : { choice }), ...(note ? { note } : {}) }, devUser);
export const addItem = (id: string, body: ManualItemBody, devUser: string) =>
  apiPost<{ workspace: Workspace }>(`${ONBOARDINGS}/${id}/items`, body, devUser);
// phase 7.22: Ignore (the excluded mapping), or Request glossary element, for columns no glossary element fits
export const decideCannotMap = (id: string, action: "ignore" | "request" | "hold", columns: string[], devUser: string) =>
  apiPost<{ workspace: Workspace }>(`${ONBOARDINGS}/${id}/cannot-map`, { action, columns }, devUser);
export const editItem = (id: string, proposalId: string, payload: Record<string, unknown>, devUser: string) =>
  apiPost<{ workspace: Workspace }>(`${ONBOARDINGS}/${id}/items/${proposalId}/edit`, { payload }, devUser);

// the steps whose items are proposals a person decides one by one (phase 7.22: "Approve all confident" is offered there)
export const ITEM_STEPS = ["glossary", "mapping", "transformations", "rules"] as const;
// ---- phase 7.20: click a rule, see its rows. A typed answer: the refusals are outcomes, not HTTP errors.
export type RuleRowsShown = {
  outcome: "rows_shown";
  rule: { rule_key: string; description: string; sql: string; element_keys: string[]; references?: RuleReference[] };
  source: "draft" | "load"; load_id: string | null;
  columns: { key: string; affected: boolean }[];
  rows: { row: number; values: Record<string, unknown>; passes: boolean; waived: boolean }[];
  counts: { rows: number; failing: number; waived: number; shown: number };
  page: number; size: number;
  distribution?: { column: string; values: { value: string | null; rows: number }[]; others: number } | null; // 7.30
};
export type RuleRowsAnswer = RuleRowsShown | { outcome: "rule_not_found" } | { outcome: "no_file"; reason: string }
  | { outcome: "sql_refused"; reason: string }
  | { outcome: "reference_not_released"; table: string; feed_code: string; element_key: string; reason: string }; // 7.32b
// ---- phase 7.38: Add rule -> Describe it. The agent proposes a spec (never SQL); code compiles it; the person previews it.
export type RuleCondition = {
  kind: "value" | "compare" | "one_row_per" | "exists_in"; column: string | null; op: string | null; value: string | null;
  value2: string | null; values: string[]; other_column: string | null; columns: string[]; feed_code: string | null;
  element_key: string | null;
};
export type RuleSpec = { combine: "all" | "any"; conditions: RuleCondition[] };
export type RuleCompiled = { outcome: "rule_compiled"; sql: string; element_keys: string[]; references: RuleReference[] };
// the compiler's typed refusals: unknown_column, bad_operator_for_type, bad_value, type_mismatch, bad_spec, reference_not_allowed
export type RuleSpecRefusal = { outcome: Exclude<string, "rule_compiled">; reason?: string; column?: string; op?: string;
                                data_type?: string; other_column?: string; feed_code?: string; element_key?: string; index?: number };
export type RuleCompileAnswer = RuleCompiled | RuleSpecRefusal;
export type RuleSpecBuilt = {
  outcome: "rule_spec_built"; proposal_id: string; log_id: string; spec: RuleSpec; rule_key: string; description: string;
  notes: string[]; query: RuleCompileAnswer; columns: { key: string; data_type: string }[]; references: RuleReference[];
  operators: Record<string, string[]>; comparisons: Record<string, string[]>;
};
export type RulePreviewAnswer = { outcome: "rule_previewed"; preview_id: string; sql: string; rows: RuleRowsShown }
  | RuleSpecRefusal;
const describe = (id: string) => `${ONBOARDINGS}/${id}`;
export const buildRuleSpec = (id: string, request: string, devUser: string) =>
  apiPost<RuleSpecBuilt>(`${describe(id)}/rule-specs`, { request }, devUser);
export const compileRuleSpec = (id: string, spec: RuleSpec, devUser: string) =>
  apiPost<RuleCompileAnswer>(`${describe(id)}/rule-specs/compile`, { spec }, devUser);
export const previewRuleSpec = (id: string, specId: string, spec: RuleSpec, size: number, devUser: string) =>
  apiPost<RulePreviewAnswer>(`${describe(id)}/rule-specs/${specId}/preview`, { spec, size }, devUser);
export const getPreviewRows = (id: string, previewId: string, page: number, size: number, devUser: string) =>
  apiGet<RuleRowsAnswer>(`${describe(id)}/rule-previews/${previewId}/rows?page=${page}&size=${size}`, devUser);
export const abandonRuleSpec = (id: string, specId: string, devUser: string) =>
  apiPost<{ outcome: "rule_spec_abandoned" }>(`${describe(id)}/rule-specs/${specId}/abandon`, {}, devUser);

export const getRuleRows = (ruleId: string, failingOnly: boolean, page: number, devUser: string, column = "") =>
  apiGet<RuleRowsAnswer>(`/api/amaze/rules/${ruleId}/rows?failing_only=${failingOnly}&page=${page}`
    + (column ? `&column=${encodeURIComponent(column)}` : ""), devUser);

export const approveConfident = (id: string, step: StepName, devUser: string) =>
  apiPost<{ step: StepName; approved: string[]; workspace: Workspace }>(
    `${ONBOARDINGS}/${id}/steps/${step}/approve-confident`, {}, devUser);

export async function setKeyPolicy(id: string, body: KeyPolicy, devUser: string): Promise<{ workspace: Workspace }> {
  const path = `${ONBOARDINGS}/${id}/key-policy`;
  const response = await fetch(path, {
    method: "PUT",
    headers: { Accept: "application/json", "Content-Type": "application/json", "X-Dev-User": devUser },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw await failure(path, response);
  return (await response.json()) as { workspace: Workspace };
}

// visibility is sent at go-live only (task 7.3a); any other step sends an empty body
export async function approveStep(id: string, visibility: Visibility | undefined, devUser: string):
    Promise<{ advance: StepAdvance; workspace: Workspace }> {
  const path = `${ONBOARDINGS}/${id}/approve`;
  const response = await fetch(path, {
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/json", "X-Dev-User": devUser },
    body: JSON.stringify(visibility ? { visibility } : {}),
  });
  if (response.status === 409) {
    const body = (await response.clone().json().catch(() => null)) as
      { detail?: { outcome?: string; message?: string; items?: OnboardingItem[] } } | null;
    if (body?.detail?.outcome === "decision_needed") {
      throw new DecisionNeeded(body.detail.message ?? "Decide the marked items first", body.detail.items ?? []);
    }
  }
  if (!response.ok) throw await failure(path, response);
  return (await response.json()) as { advance: StepAdvance; workspace: Workspace };
}

// ---- phase 7.19: glossary upload; each row is a proposal the glossary owner approves
export type UploadLabel = "new" | "update" | "unchanged" | "invalid" | "alias_conflict" | "duplicate_in_file";
export type GlossaryUploadRow = {
  row: number; key: string; label: UploadLabel; detail: string | null; changes: string[]; used_by_mappings: number | null;
  element: Record<string, unknown> | null; proposal_id: string | null;
  status?: "pending" | "approved" | "rejected" | null; decided_by?: string | null; note?: string | null;
};
export type GlossaryUploadSummary = { id: string; created_at: string; uploaded_by: string; file_name: string;
  counts: Record<string, number> };
export type GlossaryUploadPage = GlossaryUploadSummary & { rows: GlossaryUploadRow[] };
export type GlossaryUploaded = { outcome: "uploaded"; upload_id: string; file_name: string; counts: Record<string, number>;
  rows: GlossaryUploadRow[]; proposals: number };
export type GlossaryFileRefused = { outcome: "file_refused"; reason: string; detail: string };
export type ImportItem =
  | { outcome: "approved"; proposal_id: string; element: GlossaryElement }
  | { outcome: "rejected"; proposal_id: string }
  | { outcome: "refused"; proposal_id: string; reason: string; detail: string };

// The file goes up as the raw body (a refused file is an answer: 413 or 422 with `file_refused`).
export async function uploadGlossary(file: Blob, filename: string, devUser: string): Promise<GlossaryUploaded | GlossaryFileRefused> {
  const path = `/api/amaze/glossary/uploads?filename=${encodeURIComponent(filename)}`;
  const response = await fetch(path, {
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/octet-stream", "X-Dev-User": devUser },
    body: file,
  });
  if (response.ok || response.status === 413 || response.status === 422) {
    const body = (await response.clone().json().catch(() => null)) as { outcome?: string } | null;
    if (body && (body.outcome === "uploaded" || body.outcome === "file_refused")) {
      return body as GlossaryUploaded | GlossaryFileRefused;
    }
  }
  throw await failure(path, response);
}
export const decideImports = (ids: string[], decision: "approved" | "rejected", note: string, devUser: string) =>
  apiPost<{ items: ImportItem[] }>("/api/amaze/glossary/imports/decision",
                                   { proposal_ids: ids, decision, note: note.trim() || null }, devUser);
export async function getGlossaryTemplate(devUser: string): Promise<string> {
  const response = await fetch("/api/amaze/glossary/template", { headers: { Accept: "text/csv", "X-Dev-User": devUser } });
  if (!response.ok) throw new ApiError(response.status, `The template returned HTTP ${response.status}`);
  return response.text();
}

// ---- phase 7.23: the impact of a pending change (read only; the API computes it from the tables, no model)
export type Severity = "informational" | "changed" | "breaking";
export type ImpactChange =
  | { kind: "column_added" | "column_removed" | "column_ignored" | "column_waiting_for_glossary"; column: string }
  | { kind: "column_type_changed"; column: string; was: string; now: string }
  | { kind: "mapping_changed"; column: string; element_key: string }
  | { kind: "element_version_changed"; element_key: string; fields: string[] }
  | { kind: "glossary_import"; proposal_id: string }
  | { kind: "schedule_changed"; schedule: ScheduleBody }
  | { kind: "new_code_version" | "feed_paused" | "feed_deleted" | "load_held" | "delivery_missing" | "delivery_late" };
export type ImpactItem = {
  change_kind: string; summary: string; feed_code: string; product_code: string; product_name: string; severity: Severity;
  columns: { element_key: string; name: string; source_column: string | null; severity: Severity; effect: string }[];
  consumers: { count: number; user_ids: string[]; names: string[] };
};
export type ImpactResult =
  | { outcome: "impact_found"; severity: Severity; items: ImpactItem[] }
  | { outcome: "no_impact"; reason: string }
  | { outcome: "impact_target_not_found"; detail: string };
export const getImpact = (feedId: string | null, changes: ImpactChange[], devUser: string) =>
  apiPost<ImpactResult>("/api/amaze/impact", { feed_id: feedId, changes }, devUser);

// T5: the lineage of a feed (file, feed, mapped elements, product columns, consumers), its recent changes, and the glossary's use
export type Lineage =
  | { outcome: "feed_lineage"; feed: { id: string; code: string; name: string };
      file: { source_ref: string | null; last_received_at: string | null };
      columns: { source_column: string; element_key: string; element_name: string; in_product: boolean }[];
      product: { code: string; name: string } | null;
      consumers: { user_id: string; name: string; reasons: string[] }[];
      recent_changes: { at: string; kind: string; severity: Severity; summary: string; approved_by: string;
                        approved_by_name: string; told: number }[] }
  | { outcome: "dependency_target_not_found"; detail: string };
export const getLineage = (feedId: string, devUser: string) => apiGet<Lineage>(`/api/amaze/feeds/${feedId}/lineage`, devUser);
export type ElementUsage = { feeds: number; product_columns: number };
export const getGlossaryUsage = (devUser: string) => apiGet<Record<string, ElementUsage>>("/api/amaze/glossary/usage", devUser);
export type ElementDependencies =
  | { outcome: "element_dependencies"; element: { key: string; name: string; version: number; data_type: string };
      feeds: { feed: { id: string; code: string; name: string }; source_column: string }[];
      product_columns: { product_code: string; product_name: string; feed_code: string | null; source_column: string | null; shown: boolean }[] }
  | { outcome: "dependency_target_not_found"; detail: string };
export const getElementDependencies = (key: string, devUser: string) =>
  apiGet<ElementDependencies>(`/api/amaze/glossary/elements/${encodeURIComponent(key)}/dependencies`, devUser);

// ---- phase 7.25: the defect repository (every answer is a typed outcome in a 200 body)
export const DEFECT_SEVERITIES = ["critical", "high", "medium", "low"] as const;
export type DefectSeverity = (typeof DEFECT_SEVERITIES)[number];
export type DefectSourceKind = "exception_group" | "drift_finding" | "held_load" | "failed_load" | "pipeline_run" | "delivery"
  | "provider_referral" | "recurring_pattern" | "rule_failure" | "manual";
export type DefectStatus = "open" | "assigned" | "in_progress" | "fixed" | "verified" | "closed" | "rejected" | "duplicate" | "wont_fix";
export type Defect = {
  id: string; number: string; title: string; source_kind: DefectSourceKind; source_ref: string; feed_id: string | null;
  feed_code: string | null; product_id: string | null; product_code: string | null; rule_key: string | null;
  element_key: string | null; owner: string; created_by: string; created_at: string; status: DefectStatus;
  assignee: string | null; severity: DefectSeverity; updated_at: string; closed_at: string | null;
};
export type RaiseAnswer =
  | { outcome: "raised"; defect: Defect; told: string[] }
  | { outcome: "already_open"; defect_id: string; number: string; status: DefectStatus }
  | { outcome: "source_not_found"; reason: string };
export type RaiseBody = {
  source_kind: DefectSourceKind; source_ref: string | null; title: string; description: string;
  severity: DefectSeverity | null; feed?: string | null; rule_key?: string | null; element_key?: string | null;
};
export const raiseDefect = (body: RaiseBody, devUser: string) => apiPost<RaiseAnswer>("/api/amaze/defects", body, devUser);

// ---- phase 7.25, T4: suggested defects, found by code (no model); Raise is the ordinary raise, Dismiss is recorded
export type Suggestion = {
  source_kind: DefectSourceKind; source_ref: string; marker: string; feed_id: string; feed_code: string;
  rule_key: string | null; title: string; reason: string;
};
export type SuggestionsAnswer = { outcome: "suggestions_found"; suggestions: Suggestion[] } | { outcome: "no_suggestions" };
export const getDefectSuggestions = (devUser: string) => apiGet<SuggestionsAnswer>("/api/amaze/defects/suggestions", devUser);
export const dismissSuggestion = (s: Pick<Suggestion, "source_kind" | "source_ref" | "marker">, devUser: string) =>
  apiPost<{ outcome: "suggestion_dismissed" | "already_dismissed" }>(
    "/api/amaze/defects/suggestions/dismiss", { source_kind: s.source_kind, source_ref: s.source_ref, marker: s.marker }, devUser);

/** The open defects by severity and how many are past their SLA (Monitoring, the overview). */
export type OpenDefectCounts = { by_severity: Record<DefectSeverity, number>; total: number; overdue: number };

// The DefectDrafterAgent drafts the words from the evidence; it raises nothing (plan, assumption 14).
export type DraftAnswer =
  | { outcome: "draft_ready"; title: string; description: string; log_id: string }
  | { outcome: "source_not_found"; reason: string };
export const draftDefect = (sourceKind: DefectSourceKind, sourceRef: string, devUser: string) =>
  apiPost<DraftAnswer>("/api/amaze/defects/draft", { source_kind: sourceKind, source_ref: sourceRef }, devUser);

// ---- phase 7.25: the one place that builds the ref of a source, so the page and the server agree (plan, assumption 2)
export const defectRef = {
  group: (feedId: string, ruleKey: string, pattern: string) => `${feedId}|${ruleKey}|${pattern}`,
  pattern: (feedId: string, ruleKey: string, dimension: string, value: string) => `${feedId}|${ruleKey}|${dimension}|${value}`,
  drift: (feedId: string, finding: string, column: string) => `${feedId}|${finding}|${column}`,
  delivery: (feedId: string, dueAt: string) => `${feedId}|${dueAt}`,
};

// A sentence for the person, never a bare status code.
export function describeError(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 401) return "Not signed in: choose a dev user above.";
    if (err.status === 403) return err.message.includes("needs role")
      ? `Not allowed: ${err.message}` : "Not allowed: this view needs a backend role.";
    if (err.status === 503) return "Service unavailable: check the Status view.";
    if (err.status === 409) return `Not now: ${err.message}`;
    if (err.status === 422) return `Not accepted: ${err.message}`;
    return err.message;
  }
  return "The API cannot be reached. Is it running on port 8000?";
}

// ---- phase 7.30: two sample records on a mapping. A typed answer: the refusals are outcomes, not HTTP errors.
export type MappingSamplesAnswer =
  | { outcome: "samples_shown"; column: string; row_count: number;
      samples: { row: number; value: string | null; others: { column: string; value: string | null }[] }[] }
  | { outcome: "no_file"; reason: string }
  | { outcome: "column_not_found"; column: string };
export const getMappingSamples = (feedId: string, column: string, devUser: string) =>
  apiGet<MappingSamplesAnswer>(`/api/amaze/feeds/${feedId}/mapping-samples?column=${encodeURIComponent(column)}&n=2`, devUser);

// ---- phase 7.40, T1: a load's run timeline (read only), oldest first; each event has its time and its words
export type RunEventT = { event: string; at: string; words: string; detail: Record<string, unknown> };
export type RunTimelineT = {
  outcome: "timeline_shown"; load_id: string; feed_id: string; feed_code: string; purpose: string; status: string;
  events: RunEventT[]; not_recorded: string[]; note: string | null;
};
export const getRunTimeline = (loadId: string, devUser: string) =>
  apiGet<RunTimelineT>(`/api/amaze/loads/${loadId}/timeline`, devUser);

// ---- phase 7.40, T2: a feed's run benchmarks over its last 30 scheduled loads (read only)
export type RunPointT = { load_id: string; received_at: string; minutes: number };
export type RunFiguresT = {
  measure: "arrival_delay" | "load_duration" | "end_to_end"; label: string; count: number; average: number | null;
  p90: number | null; slowest: RunPointT | null; latest: RunPointT | null; note: string | null;
};
export type RunRowT = {
  load_id: string; received_at: string; status: string; expected_at: string | null; started_at: string | null;
  certified_at: string | null; arrival_delay_minutes: number | null; load_minutes: number | null;
  end_to_end_minutes: number | null;
};
export type RunsShownT = {
  outcome: "runs_shown"; feed_id: string; last: number; runs: RunRowT[]; measures: RunFiguresT[]; chart: RunPointT[];
};
export const getFeedRuns = (feedId: string, devUser: string) => apiGet<RunsShownT>(`/api/amaze/feeds/${feedId}/runs`, devUser);
