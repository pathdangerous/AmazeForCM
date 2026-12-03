import { Alert, Button, Text } from "@mantine/core";
import { useEffect, useState } from "react";
import {
  apiGet, apiPost, describeError, SLA_EVENTS, type SlaAnswer, type SlaBody, type SlaBreachT, type SlaConfigT, type SlaEvent,
  type SlaLevelT, type User,
} from "../api";
import { formatWhen } from "../theme";

// Phase 7.31, T4: "SLA and escalation" in the feed page's Schedule section (plan docs/plans/phase-7.31.md, assumption 21).
// A person's setting: per event up to 4 levels, minutes after the breach (level 1 at 0) and one or more backend users. Native
// inputs only. Below it, the breaches of the last 30 days and each level sent. The server checks the ladder again (422).
const LABEL: Record<SlaEvent, string> = { late: "Late", failed: "Failed", running_long: "Running long" };
const MAX_LEVELS = 4;
type Answer = SlaAnswer;
type Draft = { late: SlaLevelT[]; failed: SlaLevelT[]; running_long: SlaLevelT[]; running_long_minutes: string };

const draftOf = (c: SlaConfigT | null): Draft => ({
  late: c?.late ?? [], failed: c?.failed ?? [], running_long: c?.running_long ?? [],
  running_long_minutes: c?.running_long_minutes ? String(c.running_long_minutes) : "",
});

export function slaErrors(d: Draft): string[] {
  const out: string[] = [];
  for (const e of SLA_EVENTS) {
    d[e].forEach((lv, i) => {
      if (lv.recipients.length === 0) out.push(`${LABEL[e]} level ${lv.level}: choose at least one person`);
      if (i > 0 && !(lv.minutes > d[e][i - 1].minutes)) out.push(`${LABEL[e]} level ${lv.level}: more minutes than level ${i}`);
    });
  }
  const n = Number(d.running_long_minutes);
  if (d.running_long.length > 0 && !(Number.isInteger(n) && n >= 1 && n <= 1440)) {
    out.push("Running long: after how many minutes (1 to 1440) is a load running long?");
  }
  return out;
}

const bodyOf = (d: Draft): SlaBody => ({
  late: d.late, failed: d.failed, running_long: d.running_long,
  running_long_minutes: d.running_long.length > 0 ? Number(d.running_long_minutes) : null,
});

function ladderWords(levels: SlaLevelT[], name: (id: string) => string): string {
  return levels.length === 0 ? "off"
    : levels.map((lv) => `level ${lv.level} ${lv.recipients.map(name).join(", ")} at ${lv.minutes} min`).join("; ");
}

function BreachItem({ b, name }: { b: SlaBreachT; name: (id: string) => string }) {
  return (
    <li data-testid="sla-breach">
      <strong>{LABEL[b.event]}</strong>, opened {formatWhen(b.opened_at)}:{" "}
      {b.closed_at ? `closed ${formatWhen(b.closed_at)} (${b.closed_reason})` : <strong>open</strong>}. {b.detail}
      {b.sends.length > 0 && (
        <ul style={{ margin: 0, paddingLeft: 18 }}>
          {b.sends.map((s) => (
            <li key={s.level}>Level {s.level} to {s.recipients.map(name).join(", ")}, {formatWhen(s.sent_at)}</li>
          ))}
        </ul>
      )}
    </li>
  );
}

export default function SlaPanel({ feedId, me, devUser, people, scheduleKind }: {
  feedId: string; me: User | null; devUser: string; people: Record<string, string>; scheduleKind: string | null;
}) {
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reads, setReads] = useState(0);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const name = (id: string) => people[id] ?? id;
  const maySet = !!me && (me.roles.includes("backend_team") || me.roles.includes("exception_manager"));
  const oneTime = scheduleKind === "one_time";

  useEffect(() => {
    let live = true;
    apiGet<Answer>(`/api/amaze/feeds/${feedId}/sla`, devUser)
      .then((a) => { if (live) { setAnswer(a); setError(null); } })
      .catch((err: unknown) => { if (live) setError(describeError(err)); });
    return () => { live = false; };
  }, [feedId, devUser, reads]);

  const current = answer?.outcome === "sla_shown" ? answer.current : null;
  const users = answer?.backend_users ?? [];
  const errors = draft ? slaErrors(draft) : [];
  const setLevels = (e: SlaEvent, levels: SlaLevelT[]) => setDraft((d) => (d ? { ...d, [e]: levels } : d));
  const patchLevel = (e: SlaEvent, i: number, patch: Partial<SlaLevelT>) =>
    setDraft((d) => (d ? { ...d, [e]: d[e].map((lv, k) => (k === i ? { ...lv, ...patch } : lv)) } : d));

  const save = async () => {
    if (!draft) return;
    setBusy(true);
    setError(null);
    try {
      const saved = await apiPost<{ outcome: "sla_saved"; sla: SlaConfigT }>(`/api/amaze/feeds/${feedId}/sla`, bodyOf(draft), devUser);
      setNote(`Saved as version ${saved.sla.version}.`);
      setDraft(null);
      setReads((n) => n + 1);
    } catch (err: unknown) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div data-testid="sla-panel" style={{ marginTop: 12 }}>
      <h3 style={{ margin: "8px 0 4px" }}>SLA and escalation</h3>
      {answer?.arrived_not_loaded && <Text data-testid="sla-arrived">A file has arrived and is not loaded yet.</Text>}
      {answer?.outcome === "sla_not_set" && <Text className="muted" data-testid="sla-not-set">No SLA set: nobody is paged.</Text>}
      {current && (
        <>
          {SLA_EVENTS.map((e) => (
            <Text key={e} size="sm" data-testid={`sla-current-${e}`}>
              {LABEL[e]}: {ladderWords(current[e], name)}
              {e === "running_long" && current.running_long_minutes ? ` (after ${current.running_long_minutes} min)` : ""}
            </Text>
          ))}
          <p className="muted" data-testid="sla-who">
            Version {current.version}, set by {name(current.decided_by)} on {formatWhen(current.created_at)}
          </p>
        </>
      )}
      {note && <Text role="status" data-testid="sla-note">{note}</Text>}
      {maySet && answer && !draft && (
        <Button variant="default" size="xs" data-testid="sla-change" onClick={() => { setNote(null); setDraft(draftOf(current)); }}>
          {current ? "Change SLA" : "Set SLA"}
        </Button>
      )}
      {draft && (
        <div data-testid="sla-form">
          {SLA_EVENTS.map((e) => (
            <fieldset key={e} data-testid={`sla-form-${e}`} style={{ marginBottom: 8 }}>
              <legend>{LABEL[e]}{e === "late" && oneTime ? " (a one-time feed expects no deliveries)" : ""}</legend>
              {e === "running_long" && (
                <label style={{ display: "block", marginBottom: 4 }}>
                  A load is running long after{" "}
                  <input type="number" min={1} max={1440} data-testid="sla-running-long-minutes" value={draft.running_long_minutes}
                         onChange={(ev) => { const v = ev.currentTarget.value; setDraft((d) => (d ? { ...d, running_long_minutes: v } : d)); }}
                         style={{ width: 80 }} /> minutes
                </label>
              )}
              {draft[e].length === 0 && <Text size="sm" className="muted">Off: no level.</Text>}
              {draft[e].map((lv, i) => (
                <div key={lv.level} data-testid={`sla-${e}-level-${lv.level}`} style={{ marginBottom: 4 }}>
                  <label>
                    Level {lv.level} at{" "}
                    <input type="number" min={0} data-testid={`sla-${e}-level-${lv.level}-minutes`} value={lv.minutes}
                           disabled={lv.level === 1} style={{ width: 80 }}
                           onChange={(ev) => patchLevel(e, i, { minutes: Number(ev.currentTarget.value) })} />{" "}
                    minutes after the breach, tell:
                  </label>{" "}
                  {users.map((u) => (
                    <label key={u} style={{ marginRight: 8 }}>
                      <input type="checkbox" data-testid={`sla-${e}-level-${lv.level}-user-${u}`} checked={lv.recipients.includes(u)}
                             onChange={(ev) => {
                               const on = ev.currentTarget.checked;
                               patchLevel(e, i, { recipients: on ? [...lv.recipients, u] : lv.recipients.filter((r) => r !== u) });
                             }} /> {name(u)}
                    </label>
                  ))}
                </div>
              ))}
              <Button variant="default" size="xs" mr="xs" data-testid={`sla-${e}-add`}
                      disabled={draft[e].length >= MAX_LEVELS || (e === "late" && oneTime)}
                      onClick={() => {
                        const last = draft[e][draft[e].length - 1];
                        setLevels(e, [...draft[e], { level: draft[e].length + 1, minutes: last ? last.minutes + 15 : 0, recipients: [] }]);
                      }}>Add level</Button>
              <Button variant="default" size="xs" data-testid={`sla-${e}-remove`} disabled={draft[e].length === 0}
                      onClick={() => setLevels(e, draft[e].slice(0, -1))}>Remove last level</Button>
            </fieldset>
          ))}
          {errors.length > 0 && (
            <ul className="bad" data-testid="sla-errors" style={{ margin: "4px 0", paddingLeft: 18 }}>
              {errors.map((m) => <li key={m}>{m}</li>)}
            </ul>
          )}
          <Button data-testid="sla-save" disabled={errors.length > 0 || busy} onClick={save} mr="xs">Save SLA</Button>
          <Button variant="default" onClick={() => setDraft(null)}>Cancel</Button>
        </div>
      )}
      {error && <Alert color="red" variant="light" role="alert" data-testid="sla-error" mt="xs">{error}</Alert>}
      {answer?.outcome === "sla_shown" && (
        <div data-testid="sla-breaches" style={{ marginTop: 8 }}>
          <Text size="sm" data-testid="sla-counts">
            Last 30 days: {SLA_EVENTS.map((e) => `${LABEL[e].toLowerCase()} ${answer.counts[e]}`).join(", ")}
          </Text>
          {answer.breaches.length === 0 ? <Text size="sm" className="muted">No breach in the last 30 days.</Text> : (
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {answer.breaches.map((b) => <BreachItem key={b.id} b={b} name={name} />)}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
