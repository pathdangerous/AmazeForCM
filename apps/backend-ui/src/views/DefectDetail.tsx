import { Alert, Button, NativeSelect, Text, TextInput, Textarea, Title } from "@mantine/core";
import { useCallback, useEffect, useState } from "react";
import { DEFECT_SEVERITIES, describeError, words, type DefectSeverity } from "../api";
import {
  SOURCE_WORDS, assignDefect, commentDefect, getDefect, moveDefect, refusalOf, reopenDefect, setDefectSeverity,
  type DefectChange, type DefectDetailAnswer, type TimelineEventT,
} from "../defectsApi";
import { formatWhen } from "../theme";
import { Flags, SeverityChip, StatusChip, nameOf } from "./defectBits";

// Phase 7.25, T5: one defect (plan docs/plans/phase-7.25.md, assumptions 6, 7, 16 and 17): the evidence copied when it was raised,
// its timeline, and only the moves the database allows. A move the server refuses is answered in words and changes nothing.
const STEP_WORDS: Record<string, string> = { in_progress: "Start work", fixed: "Mark fixed", verified: "Mark verified", closed: "Close" };

function eventText(e: TimelineEventT, people: Record<string, string>): string {
  switch (e.event) {
    case "raised": return "raised it";
    case "assigned": return `assigned it to ${nameOf(people, e.to_value)}${e.from_value ? ` (was ${nameOf(people, e.from_value)})` : ""}`;
    case "status": return `moved it from ${words(e.from_value ?? "")} to ${words(e.to_value ?? "")}${e.related_number ? ` (a duplicate of ${e.related_number})` : ""}`;
    case "comment": return "commented";
    case "severity": return `changed the severity from ${e.from_value} to ${e.to_value}`;
    case "linked": return "saw the source again: evidence added to this defect";
    case "reopened": return `reopened it (it was ${words(e.from_value ?? "")})`;
  }
}

function Evidence({ data }: { data: Record<string, unknown> }) {
  return (
    <details data-testid="defect-evidence">
      <summary>Evidence copied when it was raised</summary>
      <dl style={{ margin: "6px 0 0" }}>
        {Object.entries(data).map(([key, value]) => (
          <div key={key} style={{ display: "flex", gap: 8 }}>
            <dt style={{ minWidth: 160 }}><code>{key}</code></dt>
            <dd style={{ margin: 0 }}>{typeof value === "object" && value !== null
              ? <pre style={{ margin: 0, whiteSpace: "pre-wrap" }}>{JSON.stringify(value, null, 1)}</pre> : String(value ?? "")}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

export default function DefectDetail({ id, devUser, people, roles = [] }: {
  id: string; devUser: string; people: Record<string, string>; roles?: string[];
}) {
  const manager = roles.includes("exception_manager"); // phase 7.26: assign, moves, severity and reopen; a comment is open to all
  const [answer, setAnswer] = useState<DefectDetailAnswer | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refused, setRefused] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [assignee, setAssignee] = useState("");
  const [note, setNote] = useState("");
  const [reason, setReason] = useState("");
  const [duplicateOf, setDuplicateOf] = useState("");
  const [severity, setSeverity] = useState<DefectSeverity>("medium");

  const load = useCallback(() => getDefect(id, devUser).then((a) => {
    setAnswer(a);
    setError(null);
    if (a.outcome === "defect_found") setSeverity(a.defect.severity);
  }).catch((err: unknown) => setError(describeError(err))), [id, devUser]);
  useEffect(() => { void load(); }, [load]);

  const act = async (work: () => Promise<DefectChange>, after?: () => void) => {
    setBusy(true);
    setRefused(null);
    try {
      const got = await work();
      const why = refusalOf(got);
      if (why) setRefused(why);
      else { after?.(); await load(); }
    } catch (err: unknown) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  };

  if (!answer) return error ? <Text role="alert" className="bad">{error}</Text> : null;
  if (answer.outcome === "defect_not_found") return <Text role="alert" className="bad">That defect does not exist.</Text>;
  const d = answer.defect;
  const open = ["open", "assigned", "in_progress", "fixed", "verified"].includes(d.status);
  const steps = answer.allowed_moves.filter((m) => m in STEP_WORDS);

  return (
    <div data-testid="defect-detail">
      <a href="#/defects">All defects</a>
      <Title order={2} mt="xs">{d.number}: {d.title}</Title>
      <div style={{ display: "flex", gap: 6, flexWrap: "wrap", margin: "4px 0" }}>
        <SeverityChip severity={d.severity} /> <StatusChip status={d.status} /> <Flags row={d} />
      </div>
      {error && <Text role="alert" className="bad">{error}</Text>}
      {d.next_load_passed && (
        <Alert color="green" role="status" mt="xs" data-testid="next-load-passed">
          Next load passed: the load received {formatWhen(d.next_load_passed.received_at, { time: true })} was released
          {d.rule_key ? ` and ${d.rule_key} flagged no row in it` : ""}
          {d.next_load_passed.trust_score !== null ? ` (trust score ${d.next_load_passed.trust_score})` : ""}. Verify the fix?{" "}
          {manager && <Button size="xs" disabled={busy} onClick={() => void act(() => moveDefect(id, "verified", devUser))}>Mark verified</Button>}
        </Alert>
      )}
      {d.recurred && (
        <Alert color="red" role="status" mt="xs" data-testid="recurred">
          Recurred: this {SOURCE_WORDS[d.source_kind]} showed again after the defect was closed.{" "}
          {manager && <Button size="xs" disabled={busy} onClick={() => void act(() => reopenDefect(id, devUser))}>Reopen</Button>}
        </Alert>
      )}
      {refused && <Alert role="alert" color="red" mt="xs" data-testid="defect-refused">{refused}</Alert>}
      <dl style={{ display: "grid", gridTemplateColumns: "max-content 1fr", gap: "2px 16px", margin: "8px 0" }}>
        <dt>Feed</dt><dd>{d.feed_id ? <a href={`#/feed/${d.feed_id}`}>{d.feed_code}</a> : d.feed_code ?? "none"}</dd>
        <dt>Product</dt><dd>{d.product_code ?? "none"}</dd>
        <dt>Source</dt><dd>{SOURCE_WORDS[d.source_kind]} <code>{d.source_ref}</code></dd>
        <dt>Rule and element</dt><dd>{d.rule_key ?? "none"} / {d.element_key ?? "none"}</dd>
        <dt>Owner</dt><dd>{nameOf(people, d.owner)}</dd>
        <dt>Assignee</dt><dd>{nameOf(people, d.assignee)}</dd>
        <dt>Raised</dt><dd>{formatWhen(d.created_at, { time: true })} by {nameOf(people, d.created_by)}</dd>
        <dt>Due</dt><dd data-testid="defect-due">{formatWhen(d.due_at, { time: true })} ({answer.sla_days[d.severity]} day{answer.sla_days[d.severity] === 1 ? "" : "s"} for {d.severity})
          {d.overdue ? ", overdue" : ""}</dd>
        {d.closed_at && <><dt>Closed</dt><dd>{formatWhen(d.closed_at, { time: true })}</dd></>}
        {answer.duplicate_of && <><dt>Duplicate of</dt><dd>{answer.duplicate_of}</dd></>}
      </dl>
      <Text fw={600}>What is wrong</Text>
      <Text size="sm" style={{ whiteSpace: "pre-wrap" }} data-testid="defect-description">{answer.description || "No description."}</Text>
      <Evidence data={answer.evidence} />

      <Title order={3} mt="md" mb="xs">Actions</Title>
      {!manager && (
        <Text size="sm" className="muted" data-testid="defect-read-only">
          Assigning, moving, grading and reopening a defect is for the exception manager. You can read everything here and comment.</Text>)}
      {open && manager ? (
        <div style={{ display: "grid", gap: 10 }} data-testid="defect-actions">
          <div style={{ display: "flex", gap: 8, alignItems: "end", flexWrap: "wrap" }}>
            <NativeSelect label="Assign to" value={assignee} onChange={(e) => setAssignee(e.currentTarget.value)}
                          data={[{ value: "", label: "Choose a person" }, ...Object.entries(people).map(([pid, n]) => ({ value: pid, label: n }))]} />
            <Button size="xs" disabled={busy || assignee === ""} onClick={() => void act(() => assignDefect(id, assignee, devUser), () => setAssignee(""))}>Assign</Button>
            <NativeSelect label="Severity" value={severity} onChange={(e) => setSeverity(e.currentTarget.value as DefectSeverity)}
                          data={DEFECT_SEVERITIES.map((s) => ({ value: s, label: s }))} />
            <Button size="xs" variant="default" disabled={busy || severity === d.severity}
                    onClick={() => void act(() => setDefectSeverity(id, severity, devUser))}>Change severity</Button>
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            {steps.map((m) => <Button key={m} size="xs" disabled={busy} onClick={() => void act(() => moveDefect(id, m, devUser))}>{STEP_WORDS[m]}</Button>)}
            {answer.allowed_moves.includes("rejected") && (
              <Button size="xs" variant="default" disabled={busy} onClick={() => void act(() => moveDefect(id, "rejected", devUser, reason.trim() ? { note: reason.trim() } : {}))}>Reject</Button>)}
          </div>
          <div style={{ display: "flex", gap: 8, alignItems: "end", flexWrap: "wrap" }}>
            <TextInput label="Reason (needed to set won't fix)" value={reason} onChange={(e) => setReason(e.currentTarget.value)} w={280} />
            <Button size="xs" variant="default" disabled={busy} onClick={() => void act(() => moveDefect(id, "wont_fix", devUser, { note: reason.trim() }))}>Won't fix</Button>
            <TextInput label="Duplicate of (number)" placeholder="DEF-0007" value={duplicateOf} onChange={(e) => setDuplicateOf(e.currentTarget.value)} w={160} />
            <Button size="xs" variant="default" disabled={busy || duplicateOf.trim() === ""}
                    onClick={() => void act(() => moveDefect(id, "duplicate", devUser, { duplicate_of: duplicateOf.trim() }))}>Link duplicate</Button>
          </div>
        </div>
      ) : !open && <Text size="sm" className="muted">This defect is {words(d.status)}: it takes no more moves{["closed"].includes(d.status) ? " but a reopening" : ""}.</Text>}
      {manager && ["fixed", "verified", "closed"].includes(d.status) && !d.recurred && (
        <Button mt="xs" size="xs" variant="default" disabled={busy} onClick={() => void act(() => reopenDefect(id, devUser))}>Reopen</Button>)}
      <Textarea mt="sm" label="Comment" rows={2} value={note} maxLength={2000} onChange={(e) => setNote(e.currentTarget.value)} />
      <Button mt="xs" size="xs" variant="default" disabled={busy || note.trim() === ""}
              onClick={() => void act(() => commentDefect(id, note.trim(), devUser), () => setNote(""))}>Add comment</Button>

      <Title order={3} mt="md" mb="xs">Timeline</Title>
      <ol data-testid="defect-timeline" style={{ listStyle: "none", padding: 0, margin: 0 }}>
        {answer.events.map((e) => (
          <li key={e.id} data-testid={`timeline-${e.event}`} style={{ borderLeft: "3px solid var(--amz-line)", padding: "2px 10px", margin: "4px 0" }}>
            <strong>{nameOf(people, e.actor)}</strong> {eventText(e, people)}
            <span className="muted"> {formatWhen(e.created_at, { time: true })}</span>
            {e.note && <div>{e.note}</div>}
          </li>
        ))}
      </ol>
    </div>
  );
}
