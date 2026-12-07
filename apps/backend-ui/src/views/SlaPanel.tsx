import { Alert, Button, Text } from "@mantine/core";
import { useEffect, useState } from "react";
import {
  apiGet, apiPost, describeError, SLA_EVENTS, type ContactT, type SlaAnswer, type SlaBody, type SlaBreachT, type SlaConfigT,
  type SlaEvent, type SlaLadders, type SlaLevelT, type SlaSide, type User,
} from "../api";
import { formatWhen } from "../theme";

// Phase 7.31, T4: "SLA and escalation" in the feed page's Schedule section (plan docs/plans/phase-7.31.md, assumption 21).
// A person's setting: per event up to 4 levels, minutes after the breach (level 1 at 0) and one or more recipients. Native
// inputs only. Below it, the breaches of the last 30 days and each level sent. The server checks the ladder again (422).
// Phase 7.31b: a second, optional ladder for the provider (sender side); a level names backend users and/or contacts. A
// contact with no app user is recorded "external, not sent" (no email leaves Amaze), and the breach list says so.
const LABEL: Record<SlaEvent, string> = { late: "Late", failed: "Failed", running_long: "Running long" };
const SIDE_LABEL: Record<SlaSide, string> = { receiver: "Our side", sender: "Provider side" };
const MAX_LEVELS = 4;
type Answer = SlaAnswer;
type Draft = { receiver: SlaLadders; sender: SlaLadders; running_long_minutes: string };

const laddersOf = (l: SlaLadders | undefined): SlaLadders => ({
  late: (l?.late ?? []).map((lv) => ({ ...lv, contacts: lv.contacts ?? [] })),
  failed: (l?.failed ?? []).map((lv) => ({ ...lv, contacts: lv.contacts ?? [] })),
  running_long: (l?.running_long ?? []).map((lv) => ({ ...lv, contacts: lv.contacts ?? [] })),
});
const draftOf = (c: SlaConfigT | null): Draft => ({
  receiver: laddersOf(c ?? undefined), sender: laddersOf(c?.sender),
  running_long_minutes: c?.running_long_minutes ? String(c.running_long_minutes) : "",
});
const prefix = (side: SlaSide, e: SlaEvent) => (side === "receiver" ? `sla-${e}` : `sla-sender-${e}`);

export function slaErrors(d: Draft): string[] {
  const out: string[] = [];
  for (const side of ["receiver", "sender"] as SlaSide[]) {
    const where = side === "sender" ? " (provider side)" : "";
    for (const e of SLA_EVENTS) {
      d[side][e].forEach((lv, i) => {
        if (lv.recipients.length === 0 && (lv.contacts ?? []).length === 0) {
          out.push(`${LABEL[e]}${where} level ${lv.level}: choose at least one person or contact`);
        }
        if (i > 0 && !(lv.minutes > d[side][e][i - 1].minutes)) out.push(`${LABEL[e]}${where} level ${lv.level}: more minutes than level ${i}`);
      });
    }
  }
  const n = Number(d.running_long_minutes);
  if ((d.receiver.running_long.length > 0 || d.sender.running_long.length > 0) && !(Number.isInteger(n) && n >= 1 && n <= 1440)) {
    out.push("Running long: after how many minutes (1 to 1440) is a load running long?");
  }
  return out;
}

// a receiver-only SLA is posted exactly as 7.31 posted it: no empty contacts, no empty sender side
const slim = (l: SlaLadders): SlaLadders => {
  const strip = (levels: SlaLevelT[]) => levels.map(({ contacts, ...lv }) => (contacts?.length ? { ...lv, contacts } : lv));
  return { late: strip(l.late), failed: strip(l.failed), running_long: strip(l.running_long) };
};
const bodyOf = (d: Draft): SlaBody => {
  const hasSender = SLA_EVENTS.some((e) => d.sender[e].length > 0);
  return {
    ...slim(d.receiver), ...(hasSender ? { sender: slim(d.sender) } : {}),
    running_long_minutes: d.receiver.running_long.length > 0 || d.sender.running_long.length > 0 ? Number(d.running_long_minutes) : null,
  };
};

function ladderWords(levels: SlaLevelT[], name: (id: string) => string, contactName: (id: string) => string): string {
  return levels.length === 0 ? "off"
    : levels.map((lv) => `level ${lv.level} ${[...lv.recipients.map(name), ...(lv.contacts ?? []).map(contactName)].join(", ")} at ${lv.minutes} min`)
      .join("; ");
}

function BreachItem({ b, name }: { b: SlaBreachT; name: (id: string) => string }) {
  return (
    <li data-testid="sla-breach">
      <strong>{LABEL[b.event]}</strong>, opened {formatWhen(b.opened_at)}:{" "}
      {b.closed_at ? `closed ${formatWhen(b.closed_at)} (${b.closed_reason})` : <strong>open</strong>}. {b.detail}
      {b.sends.length > 0 && (
        <ul style={{ margin: 0, paddingLeft: 18 }}>
          {b.sends.map((s) => (
            <li key={`${s.side ?? "receiver"}-${s.level}`} data-testid="sla-send">
              {s.side === "sender" ? "Provider side level" : "Level"} {s.level} to{" "}
              {[...s.recipients.map(name), ...(s.contacts ?? []).map((c) => c.channel === "external_pending"
                ? `${c.name} (external, not sent: ${c.email})` : `${c.name} (in the app)`)].join(", ")}, {formatWhen(s.sent_at)}
            </li>
          ))}
        </ul>
      )}
    </li>
  );
}

export default function SlaPanel({ feedId, me, devUser, people, scheduleKind, onSaved }: {
  feedId: string; me: User | null; devUser: string; people: Record<string, string>; scheduleKind: string | null;
  onSaved?: () => void;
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
  const contacts: ContactT[] = answer?.contacts ?? [];
  const contactName = (id: string) => contacts.find((c) => c.contact_id === id)?.name ?? id;
  const errors = draft ? slaErrors(draft) : [];
  const setLevels = (side: SlaSide, e: SlaEvent, levels: SlaLevelT[]) =>
    setDraft((d) => (d ? { ...d, [side]: { ...d[side], [e]: levels } } : d));
  const patchLevel = (side: SlaSide, e: SlaEvent, i: number, patch: Partial<SlaLevelT>) =>
    setDraft((d) => (d ? { ...d, [side]: { ...d[side], [e]: d[side][e].map((lv, k) => (k === i ? { ...lv, ...patch } : lv)) } } : d));

  const save = async () => {
    if (!draft) return;
    setBusy(true);
    setError(null);
    try {
      const saved = await apiPost<{ outcome: "sla_saved"; sla: SlaConfigT }>(`/api/amaze/feeds/${feedId}/sla`, bodyOf(draft), devUser);
      setNote(`Saved as version ${saved.sla.version}.`);
      setDraft(null);
      setReads((n) => n + 1);
      onSaved?.();
    } catch (err: unknown) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  };

  const ladder = (side: SlaSide, e: SlaEvent) => {
    if (!draft) return null;
    const levels = draft[side][e];
    const p = prefix(side, e);
    // the sender side lists the provider's contacts first, then ours; both sides may name backend users
    const shown = [...contacts].sort((a, b) => Number(a.side !== side) - Number(b.side !== side));
    return (
      <fieldset key={`${side}-${e}`} data-testid={`${p.replace("sla-", "sla-form-")}`} style={{ marginBottom: 8 }}>
        <legend>{LABEL[e]}{e === "late" && oneTime ? " (a one-time feed expects no deliveries)" : ""}</legend>
        {side === "receiver" && e === "running_long" && (
          <label style={{ display: "block", marginBottom: 4 }}>
            A load is running long after{" "}
            <input type="number" min={1} max={1440} data-testid="sla-running-long-minutes" value={draft.running_long_minutes}
                   onChange={(ev) => { const v = ev.currentTarget.value; setDraft((d) => (d ? { ...d, running_long_minutes: v } : d)); }}
                   style={{ width: 80 }} /> minutes
          </label>
        )}
        {levels.length === 0 && <Text size="sm" className="muted">Off: no level.</Text>}
        {levels.map((lv, i) => (
          <div key={lv.level} data-testid={`${p}-level-${lv.level}`} style={{ marginBottom: 4 }}>
            <label>
              Level {lv.level} at{" "}
              <input type="number" min={0} data-testid={`${p}-level-${lv.level}-minutes`} value={lv.minutes}
                     disabled={lv.level === 1} style={{ width: 80 }}
                     onChange={(ev) => patchLevel(side, e, i, { minutes: Number(ev.currentTarget.value) })} />{" "}
              minutes after the breach, tell:
            </label>{" "}
            {users.map((u) => (
              <label key={u} style={{ marginRight: 8 }}>
                <input type="checkbox" data-testid={`${p}-level-${lv.level}-user-${u}`} checked={lv.recipients.includes(u)}
                       onChange={(ev) => {
                         const on = ev.currentTarget.checked;
                         patchLevel(side, e, i, { recipients: on ? [...lv.recipients, u] : lv.recipients.filter((r) => r !== u) });
                       }} /> {name(u)}
              </label>
            ))}
            {shown.map((c) => (
              <label key={c.contact_id} style={{ marginRight: 8 }}>
                <input type="checkbox" data-testid={`${p}-level-${lv.level}-contact-${c.name}`}
                       checked={(lv.contacts ?? []).includes(c.contact_id)}
                       onChange={(ev) => {
                         const on = ev.currentTarget.checked;
                         const now = lv.contacts ?? [];
                         patchLevel(side, e, i, { contacts: on ? [...now, c.contact_id] : now.filter((x) => x !== c.contact_id) });
                       }} /> {c.name} ({c.organisation}{c.user_id ? "" : ", external"})
              </label>
            ))}
          </div>
        ))}
        <Button variant="default" size="xs" mr="xs" data-testid={`${p}-add`}
                disabled={levels.length >= MAX_LEVELS || (e === "late" && oneTime)}
                onClick={() => {
                  const last = levels[levels.length - 1];
                  setLevels(side, e, [...levels, { level: levels.length + 1, minutes: last ? last.minutes + 15 : 0, recipients: [], contacts: [] }]);
                }}>Add level</Button>
        <Button variant="default" size="xs" data-testid={`${p}-remove`} disabled={levels.length === 0}
                onClick={() => setLevels(side, e, levels.slice(0, -1))}>Remove last level</Button>
      </fieldset>
    );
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
              {LABEL[e]}: {ladderWords(current[e], name, contactName)}
              {e === "running_long" && current.running_long_minutes ? ` (after ${current.running_long_minutes} min)` : ""}
            </Text>
          ))}
          {SLA_EVENTS.filter((e) => (current.sender?.[e] ?? []).length > 0).map((e) => (
            <Text key={`sender-${e}`} size="sm" data-testid={`sla-current-sender-${e}`}>
              {LABEL[e]}, provider side: {ladderWords(current.sender?.[e] ?? [], name, contactName)}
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
          {(["receiver", "sender"] as SlaSide[]).map((side) => (
            <div key={side} data-testid={`sla-side-${side}`}>
              <h4 style={{ margin: "8px 0 4px" }}>{SIDE_LABEL[side]}{side === "sender" ? " (optional: the provider's people)" : ""}</h4>
              {SLA_EVENTS.map((e) => ladder(side, e))}
            </div>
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
