import { words, type OpenDefectCounts } from "../api";
import type { DefectRowT } from "../defectsApi";
import { formatWhen } from "../theme";

// Phase 7.25, T5: the small pieces the Defects list and the detail share. Severity and status are chips with their words (never
// a colour alone); "Overdue", "Recurred" and "Next load passed" are chips too.

const SEVERITY_TONE: Record<string, string> = { critical: "attention", high: "attention", medium: "neutral", low: "neutral" };
const STATUS_TONE: Record<string, string> = {
  open: "attention", assigned: "neutral", in_progress: "neutral", fixed: "neutral", verified: "good", closed: "good",
  rejected: "neutral", duplicate: "neutral", wont_fix: "neutral",
};

export function SeverityChip({ severity }: { severity: string }) {
  return <span className={`amz-chip amz-chip-${SEVERITY_TONE[severity] ?? "neutral"}`} data-testid={`severity-${severity}`}>{severity}</span>;
}

export function StatusChip({ status }: { status: string }) {
  return <span className={`amz-chip amz-chip-${STATUS_TONE[status] ?? "neutral"}`} data-testid={`status-${status}`}>{words(status)}</span>;
}

/** What needs a person's eye on one defect, in words: overdue, recurred, a load that passed. */
export function Flags({ row }: { row: DefectRowT }) {
  return (
    <>
      {row.overdue && <span className="amz-chip amz-chip-attention" data-testid="flag-overdue">Overdue</span>}{" "}
      {row.recurred && <span className="amz-chip amz-chip-attention" data-testid="flag-recurred">Recurred</span>}{" "}
      {row.next_load_passed && <span className="amz-chip amz-chip-good" data-testid="flag-next-load">Next load passed: verify?</span>}
    </>
  );
}

/** "3 (1 critical, 2 low), 1 overdue": the open defects by severity, in words (Monitoring, the overview). */
export function openDefectWords(c: OpenDefectCounts | undefined): string {
  if (!c || c.total === 0) return "none";
  const by = (["critical", "high", "medium", "low"] as const).filter((s) => c.by_severity[s] > 0).map((s) => `${c.by_severity[s]} ${s}`);
  return `${c.total} (${by.join(", ")})${c.overdue > 0 ? `, ${c.overdue} overdue` : ""}`;
}

export const day = (iso: string) => formatWhen(iso);
export const nameOf = (people: Record<string, string>, id: string | null) => (id ? people[id] ?? id : "nobody");
