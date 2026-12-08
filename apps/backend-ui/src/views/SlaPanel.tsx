import { Alert, Button, MultiSelect, Select, Table, Text, Textarea, TextInput } from "@mantine/core";
import { useEffect, useState } from "react";
import { apiGet, apiPost, describeError, type EventSlaT, type SlaAnswer, type SlaBreachT, type SlaChannel,
  type SlaConfigT, type SlaEventCode, type SlaLadderRowT, type SlaSide, type TeamT, type User } from "../api";
import { formatWhen } from "../theme";

// Phase 7.39: one catalogue and the same editor on the onboarding step and the feed page.
const sides = { receiver: "Our side", sender: "Provider side" };
const channels = { in_app: "In-app", email: "Email", sms: "SMS" };
const options = (labels: Record<string, string>) => Object.entries(labels).map(([value, label]) => ({ value, label }));
const nextLevel = (rows: SlaLadderRowT[], side: SlaSide) => 1 + Math.max(0, ...rows.filter(r => r.side === side).map(r => r.level));
function newRow(side: SlaSide, level: number, after: number): SlaLadderRowT {
  return { side, level, after, team_id: "", channels: ["in_app"], impact: null };
}
function errorsFor(e: EventSlaT, teams: TeamT[]) {
  const errors: string[] = [];
  if (e.event === "running_long" && (!e.sla_minutes || !Number.isInteger(e.sla_minutes) || e.sla_minutes < 1 || e.sla_minutes > 1440)) {
    errors.push("Enter 1 to 1440 minutes.");
  }
  for (const row of e.ladder) {
    const { side, level, after, team_id, impact } = row;
    const prefix = `${sides[side]}, level ${level}: `;
    const team = teams.find(t => t.team_id === team_id);
    const previous = e.ladder.find(r => r.side === side && r.level === level - 1);
    if (!team) errors.push(prefix + "Choose a team.");
    else if (e.ladder.some(r => r !== row && r.side === side && r.level === level && r.team_id === team_id)) {
      errors.push(prefix + "Choose each team once.");
    }
    if (level > 1 && !impact?.trim()) errors.push(prefix + "State the business impact.");
    if (!Number.isInteger(after) || after > 10080 || (level > 1 && (!previous || after <= previous.after))) {
      errors.push(prefix + "Enter more minutes than the previous level, up to 10080.");
    }
    if (!row.channels.length) errors.push(prefix + "Choose a channel.");
    if (team && row.channels.includes("sms") && !team.on_call) errors.push(prefix + `${team.name} has no on-call number.`);
    if (team && row.channels.includes("email") && !team.group_email) errors.push(prefix + `${team.name} has no group email.`);
  }
  return [...new Set(errors)];
}

// Moving or removing a team's row closes gaps on its old side. Teams at the same level share After.
function without(rows: SlaLadderRowT[], removed: SlaLadderRowT) {
  const others = rows.filter(r => r !== removed);
  if (others.some(r => r.side === removed.side && r.level === removed.level)) return others;
  return others.map(r => r.side === removed.side && r.level > removed.level
    ? { ...r, level: r.level - 1, after: r.level === 2 ? 0 : r.after } : r);
}
function BreachItem({ b, name }: { b: SlaBreachT; name: (id: string) => string }) {
  return (
    <li data-testid="sla-breach">
      <strong>{b.line ?? b.event.replaceAll("_", " ")}</strong>, opened {formatWhen(b.opened_at)}:{" "}
      {b.closed_at ? `closed ${formatWhen(b.closed_at)} (${b.closed_reason})` : <strong>open</strong>}. {b.detail}
      {b.sends.length > 0 && (
        <ul style={{ margin: 0, paddingLeft: 18 }}>
          {b.sends.map((s) => (
            <li key={`${s.side ?? "receiver"}-${s.level}`} data-testid="sla-send">
              {s.side === "sender" ? "Provider side level" : "Level"} {s.level} to{" "}
              {[...s.recipients.map(name), ...(s.contacts ?? []).map((c) => c.channel === "external_pending"
                ? `${c.name} (external, not sent: ${c.email})` : `${c.name} (in the app)`)].join(", ")}, {formatWhen(s.sent_at)}
              {s.teams?.map(t => <div key={`${t.team_id}-${t.channel}`}>{t.name}: {channels[t.channel]}{t.status === "not_sent" ? ` (not sent: ${t.address ?? "not set"})` : ""}. Impact: {t.impact ?? "not stated"}.</div>)}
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
  const [answer, setAnswer] = useState<SlaAnswer | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reads, setReads] = useState(0);
  const [draft, setDraft] = useState<EventSlaT[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const name = (id: string) => people[id] ?? id;
  const maySet = !!me && (me.roles.includes("backend_team") || me.roles.includes("exception_manager"));
  const oneTime = scheduleKind === "one_time";

  useEffect(() => {
    let live = true;
    apiGet<SlaAnswer>(`/api/amaze/feeds/${feedId}/sla`, devUser)
      .then((a) => { if (live) { setAnswer(a); setError(null); } })
      .catch((err: unknown) => { if (live) setError(describeError(err)); });
    return () => { live = false; };
  }, [feedId, devUser, reads]);

  const current = answer?.outcome === "sla_shown" ? answer.current : null;
  const save = async () => {
    if (!draft) return;
    setBusy(true);
    setError(null);
    try {
      const saved = await apiPost<{ outcome: "sla_saved"; sla: SlaConfigT }>(`/api/amaze/feeds/${feedId}/sla`, { events: draft }, devUser);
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

  const catalogue = answer?.catalogue ?? [];
  const teams = answer?.teams ?? [];
  const events = draft ?? current?.events ?? [];
  const available = catalogue.filter(c => c.notifies && !(oneTime && c.sla_kind === "wait_period") && !events.some(e => e.event === c.code));
  const errors = events.flatMap(e => {
    const type = catalogue.find(c => c.code === e.event);
    const issues = errorsFor(e, teams);
    if (oneTime && type?.sla_kind === "wait_period") issues.push("Remove this event for a one-time feed.");
    return issues.map(issue => `${type?.name ?? e.event}: ${issue}`);
  });
  const update = (event: EventSlaT, changes: Partial<EventSlaT>) => setDraft(events.map(e => e === event ? { ...e, ...changes } : e));
  const group = (e: EventSlaT) => {
    const type = catalogue.find(c => c.code === e.event);
    const title = type?.name ?? e.event;
    const rows = e.ladder;
    const replace = (ladder: SlaLadderRowT[]) => ladder.length ? update(e, { ladder }) : setDraft(events.filter(x => x !== e));
    const addSide = nextLevel(rows, "receiver") <= 4 ? "receiver" : "sender";
    const addLevel = nextLevel(rows, addSide);
    const minutes = rows.find(r => r.side === addSide && r.level === addLevel - 1)?.after;
    return <Table.Tbody key={e.event} data-testid={`sla-current-${e.event}`}>
      {rows.map((r, i) => {
        const id = `${e.event}-${i}`;
        const patch = (values: Partial<SlaLadderRowT>) => replace(rows.map(row => row === r ? { ...r, ...values } : row));
        const other = r.side === "receiver" ? "sender" : "receiver";
        const grouped = [r.side, other].map(side => ({ group: sides[side as SlaSide],
          items: teams.filter(t => t.side === side).map(t => ({ value: t.team_id, label: t.name })) })).filter(g => g.items.length);
        const label = `${title}, row ${i + 1}`;
        return <Table.Tr key={id} style={{ verticalAlign: "top" }}>
          {i === 0 && <>
            <Table.Th rowSpan={rows.length} scope="rowgroup" title={type?.fires_when}>{title}</Table.Th>
            <Table.Td rowSpan={rows.length}>{type?.sla_kind === "minutes" ? draft ?
              <TextInput type="number" min={1} max={1440} w={84} aria-label={`${title} SLA minutes`} data-testid={`${e.event}-minutes`}
                value={e.sla_minutes ?? ""} onChange={ev => update(e, { sla_minutes: ev.target.value ? Number(ev.target.value) : null })} />
              : `${e.sla_minutes} min` : type?.sla_kind === "wait_period" ? answer?.wait_minutes == null ? "Schedule wait period" :
                `${answer.wait_minutes} min (schedule)` : "At the outcome"}</Table.Td>
          </>}
          <Table.Td>{r.level}</Table.Td>
          <Table.Td>{draft ? <TextInput aria-label={`${label} after minutes`} w={84} type="number" min={0} max={10080}
            disabled={r.level === 1} data-testid={`${id}-after`} value={Number.isNaN(r.after) ? "" : r.after}
            onChange={ev => replace(rows.map(row => row.level === r.level && row.side === r.side
              ? { ...row, after: ev.target.valueAsNumber } : row))} /> : `${r.after} min`}</Table.Td>
          <Table.Td>{draft ? <Select aria-label={`${label} side`} data-testid={`${id}-side`} w={150} data={options(sides)}
            allowDeselect={false} value={r.side} onChange={value => {
              if (value !== other) return;
              const level = Math.min(nextLevel(rows, other), 4);
              const after = rows.find(row => row.side === other && row.level === level)?.after ??
                (level === 1 ? 0 : (rows.find(row => row.side === other && row.level === level - 1)?.after ?? 0) + 15);
              const rest = without(rows, r);
              rest.splice(i, 0, { ...r, side: other, level, after });
              replace(rest);
            }} /> : sides[r.side]}</Table.Td>
          <Table.Td>{draft ? <Select aria-label={`${label} team`} data-testid={`${id}-team`} w={190} searchable data={grouped}
            placeholder="Choose team" nothingFoundMessage="No matching team" value={r.team_id || null}
            onChange={value => patch({ team_id: value ?? "" })} /> : teams.find(t => t.team_id === r.team_id)?.name ?? r.team_id}</Table.Td>
          <Table.Td>{draft ? <MultiSelect aria-label={`${label} channels`} data-testid={`${id}-channel`} w={148}
            value={r.channels} data={options(channels)} onChange={value => patch({ channels: value as SlaChannel[] })} />
            : r.channels.map(c => channels[c]).join(", ")}</Table.Td>
          <Table.Td style={{ overflowWrap: "anywhere" }}>{draft ? <>
            <Textarea aria-label={`${label} impact`} data-testid={`${id}-impact`} miw={180} rows={2} resize="vertical" maxLength={500}
              placeholder={r.level > 1 ? "Business impact" : "Optional"} value={r.impact ?? ""} onChange={ev => patch({ impact: ev.target.value })} />
            <Button size="compact-xs" variant="subtle" onClick={() => replace([...rows, newRow(r.side, r.level, r.after)])}>Add team</Button>
            <Button size="compact-xs" variant="subtle" aria-label={`Remove ${label}`} onClick={() => replace(without(rows, r))}>Remove</Button>
          </> : r.impact ?? "Not stated"}</Table.Td>
        </Table.Tr>;
      })}
      {draft && <Table.Tr><Table.Td colSpan={8}>
        <Button size="xs" variant="default" disabled={addLevel > 4} data-testid={`${e.event}-add`}
          onClick={() => replace([...rows, newRow(addSide, addLevel, minutes == null ? 0 : minutes + 15)])}>Add level</Button>
      </Table.Td></Table.Tr>}
    </Table.Tbody>;
  };

  return (
    <div data-testid="sla-panel" style={{ marginTop: 12 }}>
      <h3>SLA and escalation</h3>
      {answer?.arrived_not_loaded && <Text data-testid="sla-arrived">A file has arrived and is not loaded yet.</Text>}
      {answer && !events.length && <Text className="muted" data-testid="sla-not-set">No events configured. {draft ?
        "Choose Add event, then select a team to notify." : maySet ? `Choose ${current ? "Change SLA" : "Set SLA"} to add an event.` : "Nobody is paged."}</Text>}
      {current && <Text size="sm" className="muted" data-testid="sla-who">Version {current.version}, set by {name(current.decided_by)} on {formatWhen(current.created_at)}</Text>}
      {note && <Text role="status" data-testid="sla-note">{note}</Text>}
      {maySet && answer && !draft && <Button variant="default" mt="xs" size="xs" data-testid="sla-change"
        onClick={() => { setNote(null); setDraft(events); }}>{current ? "Change SLA" : "Set SLA"}</Button>}
      {draft && <div data-testid="sla-form">
        <Select maw={320} label="Add event" placeholder="Choose an event" data-testid="sla-event" value={null}
          disabled={!available.length} data={available.map(c => ({ value: c.code, label: c.name }))}
          onChange={code => { if (code) setDraft([...events, { event: code as SlaEventCode, sla_minutes: null, ladder: [newRow("receiver", 1, 0)] }]); }} />
        <Text size="sm" className="muted" my="xs">SLA and After are in minutes. After starts at the breach. Email and SMS are recorded, not sent.</Text>
        {!teams.length && <Text>Ask the backend team to add a team under Govern, Teams.</Text>}
      </div>}
      {events.length > 0 && <Table.ScrollContainer minWidth={draft ? 1060 : 760}>
        <Table data-testid="sla-table" verticalSpacing="xs" withTableBorder>
          <Table.Thead><Table.Tr>{["Event", "SLA", "Level", "After", "Side", "Team", "Channel", "Impact"].map(h =>
            <Table.Th scope="col" key={h}>{h}</Table.Th>)}</Table.Tr></Table.Thead>
          {events.map(group)}
        </Table>
      </Table.ScrollContainer>}
      {draft && <>
          {errors.length > 0 && (
            <ul className="bad" data-testid="sla-errors" style={{ margin: "4px 0", paddingLeft: 18 }}>
              {errors.map((m) => <li key={m}>{m}</li>)}
            </ul>
          )}
          <Button data-testid="sla-save" disabled={errors.length > 0 || busy} onClick={save} mr="xs">Save SLA</Button>
          <Button variant="default" onClick={() => setDraft(null)}>Cancel</Button>
      </>}
      {error && <Alert color="red" variant="light" role="alert" data-testid="sla-error" mt="xs">{error}</Alert>}
      {answer?.outcome === "sla_shown" && (
        <div data-testid="sla-breaches" style={{ marginTop: 8 }}>
          <Text size="sm" data-testid="sla-counts">
            Last 30 days: {Object.entries(answer.counts).map(([e, n]) => `${e.replaceAll("_", " ")} ${n}`).join(", ")}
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
