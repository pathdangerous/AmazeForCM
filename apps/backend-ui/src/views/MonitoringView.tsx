import { Button, Group, NativeSelect, Text, TextInput } from "@mantine/core";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import DataGrid, { type DataGridColumn } from "../../../ui-shared/DataGrid";
import { LoadingSkeleton, SectionCard } from "../../../ui-shared/phase711";
import {
  apiPost, describeError, getMonitoring, words, type DeliveryDay, type SlaChecked, type MonitoringAlert, type MonitoringAnswer, type MonitoringRow,
  type MonitoringSeverity as Severity,
} from "../api";
import { formatWhen } from "../theme";
import { openDefectWords } from "./defectBits";
import OnCallPanel from "./OnCallPanel";

// Phase 7.24: one row per registered feed for one UTC day (plan docs/plans/phase-7.24.md). Read only. Every status is a fill
// AND a word (the tokens are pairs in theme.ts, CONTRAST_PAIRS); each cell is a link to the feed page section it comes from.
type Shown = Extract<MonitoringAnswer, { outcome: "monitoring_shown" }>;
const SEVERITIES: Severity[] = ["red", "amber", "green"];
const MARK: Record<Severity, string> = { red: "●", amber: "▲", green: "✓" };
const LABEL: Record<Severity, string> = { red: "Red", amber: "Amber", green: "Green" };
const KINDS = { recurring: "Recurring", one_time: "One-time", not_set: "Not set" } as const;
// The delivery fills are the 7.21 tokens: a status with no fill of its own is the neutral one.
const DELIVERY_FILL: Record<DeliveryDay, string> = {
  on_time: "on-time", late: "late", missing: "missing", awaited: "awaited", unexpected: "held", not_due: "awaited",
  not_scheduled: "awaited", one_time: "awaited",
};
const LOAD_FILL: Record<string, string> = { released: "on-time", held: "held", quarantined: "quarantined", loaded: "awaited" };
const ALERT_LABEL = { delivery_missing: "Delivery missing", load_held: "Load held", impact: "Impact" } as const;
const fill = (token: string) => ({ background: `var(--amz-${token})`, color: `var(--amz-${token}-text)`, borderRadius: 4, padding: "1px 8px",
                                   display: "inline-block", fontWeight: 600 });
const todayUtc = () => new Date().toISOString().slice(0, 10);

function deliveryWord(r: MonitoringRow): string {
  const d = r.delivery;
  const base = d.status === "late" ? `late ${d.late_minutes ?? "?"} min` : d.status === "not_due" ? "none due"
    : d.status === "one_time" ? "one-time load" : words(d.status);
  return d.unexpected_loads > 0 && d.status !== "unexpected" ? `${base} (+${d.unexpected_loads} unexpected)` : base;
}

// A cell: a fill (when it has one) and a word, as a link to the feed page section.
function Cell({ testid, href, fillToken, children }: { testid: string; href: string; fillToken?: string; children: ReactNode }) {
  return (
    <span data-testid={testid} style={fillToken ? fill(fillToken) : undefined}>
      <a href={href} style={fillToken ? { color: "inherit", textDecoration: "underline" } : undefined}>{children}</a>
    </span>
  );
}

function Alerts({ alerts }: { alerts: MonitoringAlert[] }) {
  return (
    <SectionCard title="Recent alerts">
      <div data-testid="monitoring-alerts">
        {alerts.length === 0 ? <Text className="muted">No alerts.</Text> : (
          <ul style={{ margin: 0, paddingLeft: 18 }}>
            {alerts.map((a, i) => (
              <li key={`${a.at}-${i}`} data-testid="monitoring-alert">
                <span className="muted">{formatWhen(a.at)}</span> <strong>{ALERT_LABEL[a.kind]}</strong>{" "}
                {a.feed_id ? <a href={`#/feed/${a.feed_id}`}>{a.feed_code}</a> : a.feed_code} {a.text}
              </li>
            ))}
          </ul>
        )}
      </div>
    </SectionCard>
  );
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

// Phase 7.31, T3: "Check SLAs now" runs the 5-minute job's own check (the exception manager only); its counts in words.
function SlaCheckNow({ devUser, onDone }: { devUser: string; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const run = async () => {
    setBusy(true);
    try {
      const c = await apiPost<SlaChecked>("/api/amaze/sla/check", {}, devUser);
      setSaid(`SLA check: ${plural(c.opened, "breach", "breaches")} opened, ${plural(c.sent, "level", "levels")} sent, ${c.closed} closed`
              + ` (${plural(c.feeds, "feed", "feeds")} with an SLA${c.arrived_not_loaded ? `; ${c.arrived_not_loaded} with a file arrived, not loaded` : ""}).`);
      onDone();
    } catch (err: unknown) {
      setSaid(`SLA check failed: ${describeError(err)}`);
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <Button variant="default" data-testid="sla-check-now" disabled={busy} onClick={run}>Check SLAs now</Button>
      {said && <Text size="sm" role="status" data-testid="sla-check-result">{said}</Text>}
    </>
  );
}

export default function MonitoringView({ devUser, people, refreshMs = 60_000, roles = [] }: {
  devUser: string; people: Record<string, string>; refreshMs?: number; roles?: string[];
}) {
  const today = todayUtc();
  const [day, setDay] = useState(today);
  const [answer, setAnswer] = useState<MonitoringAnswer | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [paused, setPaused] = useState(false);
  const [filters, setFilters] = useState<{ severity: Severity | ""; owner: string; kind: string }>({ severity: "", owner: "", kind: "" });
  const isToday = day === today;
  const change = (patch: Partial<typeof filters>) => setFilters((f) => ({ ...f, ...patch })); // a value, never an event, goes in
  const name =(id: string | null) => (id ? people[id] ?? id : "no owner");

  useEffect(() => {
    if (!devUser) return;
    let live = true;
    getMonitoring(isToday ? null : day, devUser)
      .then((next) => { if (live) { setAnswer(next); setError(null); } })
      .catch((err: unknown) => { if (live) setError(describeError(err)); });
    return () => { live = false; };
  }, [devUser, day, isToday, attempt]);

  useEffect(() => {
    if (paused || !isToday) return;
    const timer = setInterval(() => setAttempt((n) => n + 1), refreshMs);
    return () => clearInterval(timer);
  }, [paused, isToday, refreshMs]);

  const shown: Shown | null = answer?.outcome === "monitoring_shown" ? answer : null;
  const rows = useMemo(() => (shown?.rows ?? []).filter((r) =>
    (!filters.severity || r.severity === filters.severity) && (!filters.owner || r.owner_id === filters.owner)
    && (!filters.kind || r.schedule_kind === filters.kind)), [shown, filters]);
  const owners = useMemo(() => [...new Set((shown?.rows ?? []).map((r) => r.owner_id).filter((o): o is string => o !== null))].sort(), [shown]);
  const link = (r: MonitoringRow, section: string) => `#/feed/${r.feed_id}/${section}`;

  const columns: DataGridColumn<MonitoringRow>[] = [
    { key: "severity", label: "Status", value: (r) => ["red", "amber", "green"].indexOf(r.severity), render: (r) => (
      <>
        <span data-testid="severity" style={fill(`sev-${r.severity}`)}><span aria-hidden="true">{MARK[r.severity]} </span>{LABEL[r.severity]}</span>
        {r.reasons.length > 0 && <div className="muted" style={{ fontSize: 12 }}>{r.reasons.join("; ")}</div>}
        <OnCallPanel items={r.on_call ?? []} />
      </>) },
    { key: "feed", label: "Feed", value: (r) => r.feed_code, render: (r) => (
      <><a href={`#/feed/${r.feed_id}`}><strong>{r.feed_code}</strong></a><div className="muted" style={{ fontSize: 12 }}>{r.feed_name}</div></>) },
    { key: "owner", label: "Owner", value: (r) => name(r.owner_id), render: (r) => name(r.owner_id) },
    { key: "schedule", label: "Schedule", value: (r) => r.schedule_kind, render: (r) => (
      <span data-testid="schedule">{r.schedule_kind === "recurring" ? r.schedule : r.schedule_kind === "one_time" ? "one-time load" : "not set"}</span>) },
    { key: "delivery", label: "Delivery", value: (r) => r.delivery.status, render: (r) => (
      <Cell testid="delivery" href={link(r, "deliveries")} fillToken={`dlv-${DELIVERY_FILL[r.delivery.status]}`}>{deliveryWord(r)}</Cell>) },
    { key: "last", label: "Last load", value: (r) => r.last_load?.received_at ?? "", render: (r) => (
      r.last_load ? (
        <Cell testid="last-load" href={link(r, "loads")} fillToken={`dlv-${LOAD_FILL[r.last_load.status] ?? "awaited"}`}>
          {words(r.last_load.status)}{r.last_load.trust_score !== null ? `, trust ${r.last_load.trust_score}` : ""}
          {` · ${formatWhen(r.last_load.received_at)}`}
        </Cell>) : <span className="muted">no load yet</span>) },
    { key: "held", label: "Held loads", value: (r) => r.held_loads, numeric: true, render: (r) => (
      <Cell testid="held-loads" href={link(r, "loads")}>{r.held_loads}</Cell>) },
    { key: "exceptions", label: "Open exception groups", value: (r) => r.open_exception_groups, numeric: true, render: (r) => (
      <Cell testid="open-exceptions" href={link(r, "exceptions")}>{r.open_exception_groups}</Cell>) },
    { key: "drift", label: "Open drift findings", value: (r) => r.open_drift_findings, numeric: true, render: (r) => (
      <Cell testid="open-drift" href={link(r, "drift")}>{r.open_drift_findings}{r.breaking_drift ? " · breaking" : ""}</Cell>) },
    { key: "defects", label: "Open defects", value: (r) => r.open_defects?.total ?? 0, numeric: true, render: (r) => (
      <Cell testid="open-defects" href={link(r, "defects")}>{openDefectWords(r.open_defects)}</Cell>) },
    { key: "pipeline", label: "Last pipeline run", value: (r) => r.pipeline?.outcome ?? "", render: (r) => (
      r.pipeline ? <Cell testid="pipeline" href={link(r, "code")}>{words(r.pipeline.outcome)}</Cell> : <span className="muted">no run yet</span>) },
    { key: "next", label: "Next expected", value: (r) => r.next_expected ?? "", render: (r) => (
      r.next_expected ? formatWhen(r.next_expected) : <span className="muted">none</span>) },
    { key: "consumers", label: "Consumers", value: (r) => r.consumers, numeric: true, render: (r) => (
      <Cell testid="consumers" href={link(r, "impact")}>{r.consumers}</Cell>) },
  ];

  return (
    <section className="monitoring-page">
      <div className="page-heading">
        <div><div className="breadcrumbs">Home / Overview</div><h1>Monitoring</h1></div>
      </div>
      <Group gap="sm" align="end" mb="sm">
        <TextInput label="Date" type="date" value={day} max={today} w={170}
                   onChange={(e) => { const next = e.currentTarget.value; if (next) setDay(next); }} />
        <Button variant="default" disabled={isToday} onClick={() => setDay(today)}>Today</Button>
        <Button variant="default" aria-pressed={paused} disabled={!isToday} onClick={() => setPaused(!paused)}>
          {paused ? "Resume auto-refresh" : "Pause auto-refresh"}</Button>
        <Text size="sm" className="muted">
          {isToday ? (paused ? "Auto-refresh is paused." : `Reads again every ${Math.round(refreshMs / 1000)} seconds.`)
            : "Auto-refresh is off for a past day."}
          {shown && ` As of ${formatWhen(shown.as_of)}.`}
        </Text>
        {roles.includes("exception_manager") && <SlaCheckNow devUser={devUser} onDone={() => setAttempt((n) => n + 1)} />}
      </Group>
      {error && !answer && <div className="amz-error" role="alert"><p>{error}</p>
        <Button variant="default" onClick={() => setAttempt((n) => n + 1)}>Try again</Button></div>}
      {error && answer && <Text role="alert" className="bad" mb="xs">Could not refresh ({error}). Showing the last rows.</Text>}
      {!answer && !error && <LoadingSkeleton label="Loading monitoring" />}
      {answer?.outcome === "no_registered_feeds" && <Text data-testid="monitoring-empty">No feed is registered yet: nothing to monitor.</Text>}
      {answer?.outcome === "date_in_future" && (
        <Text data-testid="monitoring-empty">{formatWhen(answer.date)} is in the future: there is nothing to show yet.</Text>)}
      {shown && (
        <>
          {shown.history_note && <Text size="sm" className="muted" mb="xs" data-testid="monitoring-history-note">{shown.history_note}</Text>}
          {shown.defects && (
            <Text size="sm" mb="xs" data-testid="monitoring-defects">
              Open defects: {openDefectWords(shown.defects)}. <a href="#/defects">Open the Defects page</a>
            </Text>)}
          <Group gap="xs" mb="sm" aria-label="Feeds by status">
            {SEVERITIES.map((s) => (
              <button key={s} type="button" className="amz-button" data-testid={`count-${s}`} aria-pressed={filters.severity === s}
                      style={fill(`sev-${s}`)} onClick={() => setFilters((f) => ({ ...f, severity: f.severity === s ? "" : s }))}>
                {LABEL[s]} {shown.counts[s]}
              </button>
            ))}
          </Group>
          <Group gap="sm" align="end" mb="sm">
            <NativeSelect label="Status" value={filters.severity} onChange={(e) => change({ severity: e.currentTarget.value as Severity | "" })}
                          data={[{ value: "", label: "All" }, ...SEVERITIES.map((s) => ({ value: s, label: LABEL[s] }))]} />
            <NativeSelect label="Owner" value={filters.owner} onChange={(e) => change({ owner: e.currentTarget.value })}
                          data={[{ value: "", label: "All owners" }, ...owners.map((o) => ({ value: o, label: name(o) }))]} />
            <NativeSelect label="Schedule" value={filters.kind} onChange={(e) => change({ kind: e.currentTarget.value })}
                          data={[{ value: "", label: "All" }, ...Object.entries(KINDS).map(([value, label]) => ({ value, label }))]} />
          </Group>
          {rows.length === 0 ? <Text data-testid="monitoring-empty">No feed matches these filters.</Text> : (
            <DataGrid rows={rows} columns={columns} rowKey={(r) => r.feed_id} pageSize={Math.max(25, rows.length)} filters={false}
                      sortable={false} showPagination={false} aria-label="Feeds" data-testid="monitoring-table"
                      rowProps={(r) => ({ "data-testid": `monitoring-row-${r.feed_code}` })} />
          )}
          <Alerts alerts={shown.alerts} />
        </>
      )}
    </section>
  );
}
