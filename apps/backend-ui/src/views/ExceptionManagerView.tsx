import { Button, Drawer, Group, NativeSelect, Text, TextInput } from "@mantine/core";
import { useEffect, useMemo, useState } from "react";
import DataGrid, { type DataGridColumn } from "../../../ui-shared/DataGrid";
import { LoadingSkeleton, SectionCard } from "../../../ui-shared/phase711";
import {
  MANAGED_STATUSES, decideExceptionGroups, defectRef, describeError, getExceptionManager, proposeExceptionFixes, rerunHeldLoad,
  words,
  type ExceptionManagerAnswer, type ManagedGroup, type ManagedStatus, type ManagerFilters,
} from "../api";
import { formatWhen } from "../theme";
import RaiseDefect from "./RaiseDefect";
import { rerunWords, sample } from "./ExceptionsSection";
import RuleRowsButton from "./RuleRowsPanel";

// Phase 7.24: every exception group of every held load, across all feeds (plan docs/plans/phase-7.24.md). The list is one
// read. The three actions are the feed page's own endpoints, called once per load of the selection; each load answers with
// its own typed outcome or its refusal, shown per feed. Nothing here is a check: the server's approver rules are.

type Kind = "propose" | "approve" | "rerun";
type Outcome = { loadId: string; feed: string; ok: boolean; text: string };
const TONE: Record<ManagedStatus, "good" | "attention" | "neutral"> = {
  open: "attention", fix_proposed: "neutral", waiting_owner: "neutral", referred_to_provider: "neutral", resolved: "good",
  rerun_held: "attention", rerun_released: "good",
};
const NEXT: Record<ManagedStatus, string> = {
  open: "the exception manager proposes or adds a fix",
  fix_proposed: "a fix waits for a decision",
  waiting_owner: "a waiver waits for the data owner",
  referred_to_provider: "the exception manager reruns once the provider has corrected the file",
  resolved: "the exception manager reruns the load",
  rerun_held: "the exception manager reruns the load again, or fixes what is still flagged",
  rerun_released: "nothing: the rerun was released",
};
const STATE_WORDS: Record<string, string> = {
  waiting_for_owner: "waiting for the data owner", waived: "waived", referred: "referred to the provider",
  transformation_approved: "transformation approved", fix_pending: "still waiting for a decision",
};
const ACTION: Record<string, string> = { waive: "Waive", refer: "Refer to the provider", transformation: "Transformation" };
const REASON: Record<string, string> = { transformation_pending: "a transformation waits", rejected_before: "rejected before", no_fix_found: "no fix found" };
const keyOf = (g: ManagedGroup) => `${g.load_id}:${g.group_key}`;
const plural = (n: number, noun: string) => `${n} ${noun}${n === 1 ? "" : "s"}`;

function StatusWord({ status }: { status: ManagedStatus }) {
  return <span className={`amz-chip amz-chip-${TONE[status]}`} data-testid={`status-${status}`}>{words(status)}</span>;
}

function fixText(fix: NonNullable<ManagedGroup["fix"]>, name: (id: string) => string): string {
  const what = fix.action === "transformation" ? `Transformation ${fix.steps.map((s) => String(s.op)).join(", ")}`
    : `${ACTION[fix.action] ?? fix.action}: ${fix.reason}`;
  return `${what} (${fix.origin === "manual" ? `added by ${fix.author ? name(fix.author) : fix.author}` : "agent"})`;
}

function Detail({ group, devUser, name }: { group: ManagedGroup; devUser: string; name: (id: string) => string }) {
  const pending = group.status === "fix_proposed" || group.status === "waiting_owner";
  const next = pending && group.next_role
    ? `waits for the ${words(group.next_role)}${group.next_person ? `, ${name(group.next_person)}` : ""}` : NEXT[group.status];
  return (
    <div data-testid="manager-detail">
      <Text size="sm">{group.description ?? "No description: the rule is not current."}</Text>
      <Text size="sm" mt={4}>
        <a href={`#/feed/${group.feed_id}`}><strong>{group.feed_code}</strong></a>
        {group.product_code && <> · product <code>{group.product_code}</code></>} · {plural(group.consumers, "consumer")} affected
      </Text>
      <Text size="sm" mt={4}>
        Pattern <code>{group.pattern}</code> · {plural(group.rows_flagged, "row")} flagged · first seen {formatWhen(group.first_seen)} ·{" "}
        {plural(group.age_days, "day")} open
      </Text>
      <Group gap="xs" mt="xs">
        <StatusWord status={group.status} />
        <Text size="sm">{next}</Text>
      </Group>
      <Text fw={600} mt="md">Samples</Text>
      <ul style={{ margin: 0, paddingLeft: 18 }}>
        {group.samples.map((s) => <li key={s.row_number}>row {s.row_number}: {sample(s.values, group.elements)}</li>)}
      </ul>
      <Text fw={600} mt="md">Fix</Text>
      {group.fix ? <Text size="sm">{fixText(group.fix, name)}</Text> : <Text size="sm" className="muted">No fix proposed yet.</Text>}
      <Text fw={600} mt="md">Decisions so far</Text>
      {group.decisions.length === 0 ? <Text size="sm" className="muted">None yet.</Text> : (
        <ul style={{ margin: 0, paddingLeft: 18 }}>
          {group.decisions.map((d) => (
            <li key={d.step}>
              {`${words(d.role)} ${d.decision} (step ${d.step})${d.note ? `: ${d.note}` : ""}`}
              <span className="muted"> {name(d.decided_by)}, {formatWhen(d.at)}</span>
            </li>
          ))}
        </ul>
      )}
      <Group gap="sm" mt="md">
        {group.rule_id && <RuleRowsButton ruleId={group.rule_id} ruleKey={group.rule_key} devUser={devUser} />}
        <a href={`#/feed/${group.feed_id}/exceptions`}>Open feed</a>
      </Group>
      <Group gap="sm" mt="xs" align="start" data-testid="manager-defect">
        <RaiseDefect devUser={devUser} source={{
          kind: "exception_group", ref: defectRef.group(group.feed_id, group.rule_key, group.pattern),
          title: `${group.rule_key} flags ${plural(group.rows_flagged, "row")} of ${group.feed_code}`,
          description: group.description ?? "" }} />
        {group.status === "referred_to_provider" && (
          <RaiseDefect devUser={devUser} label="Raise defect for the referral" source={{
            kind: "provider_referral", ref: defectRef.group(group.feed_id, group.rule_key, group.pattern),
            title: `${group.feed_code} sent ${group.rule_key} values the provider must correct`,
            description: group.fix?.reason ?? "" }} />
        )}
      </Group>
    </div>
  );
}

export default function ExceptionManagerView({ devUser, roles, people }: {
  devUser: string; roles: string[]; people: Record<string, string>;
}) {
  const [filters, setFilters] = useState<ManagerFilters>({ feed: "", rule: "", status: "", age: "", load: "" });
  const [loads, setLoads] = useState<Record<string, { feed_code: string; received_at: string; version: number | null }>>({});
  const [page, setPage] = useState(1);
  const [answer, setAnswer] = useState<ExceptionManagerAnswer | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [feeds, setFeeds] = useState<Record<string, string>>({});
  const [rules, setRules] = useState<string[]>([]);
  const [selected, setSelected] = useState<Record<string, boolean>>({});
  const [detail, setDetail] = useState<ManagedGroup | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [refreshing, setRefreshing] = useState(false); // an action is done and the list is being read again: nothing on it is current
  const [results, setResults] = useState<Outcome[]>([]);
  const steward = roles.includes("exception_manager"); // phase 7.26: propose and rerun are the exception manager's
  const decider = steward || roles.includes("data_owner");
  const name = (id: string) => people[id] ?? id;

  useEffect(() => {
    if (!devUser) return;
    let live = true;
    getExceptionManager(filters, page, devUser).then((next) => {
      if (!live) return;
      setAnswer(next);
      setError(null);
      if (next.outcome !== "feed_not_found") {
        setFeeds((old) => ({ ...old, ...Object.fromEntries(next.counts.by_feed.map((c) => [c.feed_id, c.feed_code])) }));
        setLoads((old) => ({ ...old, ...Object.fromEntries((next.counts.by_load ?? []).map((c) => [c.load_id, c])) }));
        setRules((old) => [...new Set([...old, ...next.counts.by_rule.map((c) => c.rule_key)])].sort());
      }
    }).catch((err: unknown) => { if (live) setError(describeError(err)); })
      .finally(() => { if (live) setRefreshing(false); });
    return () => { live = false; };
  }, [devUser, filters, page, attempt]);

  const change = (patch: Partial<ManagerFilters>) => { setFilters((old) => ({ ...old, ...patch })); setPage(1); };
  const groups = answer?.outcome === "exceptions_found" ? answer.groups : [];
  const chosen = groups.filter((g) => selected[keyOf(g)]);
  const byLoad = useMemo(() => {
    const map = new Map<string, { feed: string; groups: ManagedGroup[] }>();
    for (const g of chosen) map.set(g.load_id, { feed: g.feed_code, groups: [...(map.get(g.load_id)?.groups ?? []), g] });
    return map;
  }, [chosen]);

  async function one(kind: Kind, loadId: string, picked: ManagedGroup[]): Promise<{ ok: boolean; text: string }> {
    if (kind === "propose") {
      const r = (await proposeExceptionFixes(loadId, devUser)).result;
      const none = r.no_fix.length > 0
        ? `${plural(r.no_fix.length, "group")} got none (${[...new Set(r.no_fix.map((n) => REASON[n.reason] ?? words(n.reason)))].join(", ")})` : "";
      if (r.outcome === "fixes_proposed") {
        const made = r.proposal_ids?.length ?? 0;
        return { ok: true, text: `${made} ${made === 1 ? "fix" : "fixes"} proposed${none ? `, ${none}` : ""}. Nothing changes until people decide them.` };
      }
      return { ok: true, text: none ? `No fix proposed: ${none}.` : "No open group to ask about." };
    }
    if (kind === "approve") {
      const waiting = picked.filter((g) => g.fix?.status === "pending");
      const left = picked.length - waiting.length;
      if (waiting.length === 0) return { ok: false, text: "No selected group has a fix waiting." };
      const r = (await decideExceptionGroups(loadId, { group_keys: waiting.map((g) => g.group_key), decision: "approved" }, devUser)).result;
      const states = new Map<string, number>();
      for (const d of r.decided ?? []) states.set(d.state, (states.get(d.state) ?? 0) + 1);
      const parts = [...states].map(([state, n]) => `${n} ${STATE_WORDS[state] ?? words(state)}`).join(", ");
      const note = left > 0 ? ` ${plural(left, "selected group")} had no fix waiting and ${left === 1 ? "was" : "were"} left alone.` : "";
      return { ok: true, text: `approved ${plural(waiting.length, "group")}${parts ? `: ${parts}` : ""}.${note}` };
    }
    return { ok: true, text: rerunWords((await rerunHeldLoad(loadId, reason.trim(), devUser)).result) };
  }

  async function run(kind: Kind) {
    setBusy(true);
    setResults([]);
    const out: Outcome[] = [];
    for (const [loadId, { feed, groups: picked }] of byLoad) {
      try {
        out.push({ loadId, feed, ...(await one(kind, loadId, picked)) });
      } catch (err: unknown) {
        out.push({ loadId, feed, ok: false, text: `Refused: ${describeError(err)}` });
      }
    }
    setResults(out);
    setSelected({});
    setRefreshing(true);
    setBusy(false);
    setAttempt((n) => n + 1);
  }

  const columns: DataGridColumn<ManagedGroup>[] = [
    { key: "pick", label: "Select", value: () => "", sortable: false, filterable: false, render: (g) => (
      <input type="checkbox" aria-label={`Select group ${g.group_key} of ${g.feed_code}`} checked={!!selected[keyOf(g)]}
             onClick={(e) => e.stopPropagation()}
             onChange={(e) => { const on = e.currentTarget.checked; setSelected((old) => ({ ...old, [keyOf(g)]: on })); }} />) },
    { key: "feed", label: "Feed", value: (g) => g.feed_code, render: (g) => (
      <a href={`#/feed/${g.feed_id}`} onClick={(e) => e.stopPropagation()}><strong>{g.feed_code}</strong></a>) },
    { key: "product", label: "Product", value: (g) => g.product_code, render: (g) => g.product_code ?? <span className="muted">none yet</span> },
    { key: "rule", label: "Rule", value: (g) => g.rule_key, render: (g) => (
      <><code>{g.rule_key}</code>{g.description && <div className="muted">{g.description}</div>}</>) },
    { key: "pattern", label: "Pattern", value: (g) => g.pattern, render: (g) => <code>{g.pattern}</code> },
    { key: "rows", label: "Rows flagged", value: (g) => g.rows_flagged, numeric: true },
    { key: "sample", label: "Sample", value: (g) => g.samples[0] ? sample(g.samples[0].values, g.elements) : "", render: (g) => (
      g.samples[0] ? `row ${g.samples[0].row_number}: ${sample(g.samples[0].values, g.elements)}` : <span className="muted">none</span>) },
    { key: "seen", label: "First seen", value: (g) => g.first_seen, render: (g) => formatWhen(g.first_seen) },
    { key: "age", label: "Age (days)", value: (g) => g.age_days, numeric: true },
    { key: "status", label: "Status", value: (g) => g.status, render: (g) => <StatusWord status={g.status} /> },
    { key: "next", label: "Decides next", value: (g) => g.next_role, render: (g) => (
      g.next_role ? <>{words(g.next_role)}{g.next_person && <div className="muted">{name(g.next_person)}</div>}</> : <span className="muted">nobody</span>) },
    { key: "consumers", label: "Consumers", value: (g) => g.consumers, numeric: true },
    { key: "open", label: "Details", value: () => "", sortable: false, filterable: false, render: (g) => (
      <Button size="compact-xs" variant="default" aria-label={`Details of group ${g.group_key} of ${g.feed_code}`}
              onClick={(e) => { e.stopPropagation(); setDetail(g); }}>Details</Button>) },
  ];

  const counts = answer && answer.outcome !== "feed_not_found" ? answer.counts : null;
  const pages = answer?.outcome === "exceptions_found" ? Math.max(1, Math.ceil(answer.total / answer.page_size)) : 1;
  const chip = (id: string, label: string, pressed: boolean, onClick: () => void) => (
    <button key={id} type="button" data-testid={id} aria-pressed={pressed} className="amz-button" onClick={onClick}>{label}</button>);

  return (
    <section className="exception-manager-page">
      <div className="page-heading">
        <div><div className="breadcrumbs">Home / Operate</div><h1>Exception manager</h1></div>
      </div>
      <Text className="muted" mb="sm">
        Every exception group of every held load, across all feeds. Agents propose, people decide, rules execute: nothing here
        changes data until a person approves, and the approver rules are the server&apos;s.
      </Text>
      {error && <div className="amz-error" role="alert"><p>{error}</p>
        <Button variant="default" onClick={() => setAttempt((n) => n + 1)}>Try again</Button></div>}
      {!answer && !error && <LoadingSkeleton label="Loading exceptions" />}
      {answer && (
        <>
          <Group gap="sm" align="end" mb="sm" data-testid="manager-filters">
            <NativeSelect label="Feed" value={filters.feed} onChange={(e) => change({ feed: e.currentTarget.value })}
                          data={[{ value: "", label: "All feeds" }, ...Object.entries(feeds).map(([id, code]) => ({ value: id, label: code }))]} />
            <NativeSelect label="Load" value={filters.load} onChange={(e) => change({ load: e.currentTarget.value })}
                          data={[{ value: "", label: "All loads" }, ...Object.entries(loads)
                            .sort(([, a], [, b]) => a.received_at.localeCompare(b.received_at) || a.feed_code.localeCompare(b.feed_code))
                            .map(([id, l]) => ({ value: id, label: `${l.feed_code}, ${formatWhen(l.received_at)}, code version ${l.version ?? "?"}` }))]} />
            <NativeSelect label="Rule" value={filters.rule} onChange={(e) => change({ rule: e.currentTarget.value })}
                          data={[{ value: "", label: "All rules" }, ...rules.map((r) => ({ value: r, label: r }))]} />
            <NativeSelect label="Status" value={filters.status} onChange={(e) => change({ status: e.currentTarget.value as ManagedStatus | "" })}
                          data={[{ value: "", label: "Open and in progress" }, ...MANAGED_STATUSES.map((s) => ({ value: s, label: words(s) }))]} />
            <TextInput label="Older than (days)" type="number" min={0} w={150} value={filters.age}
                       onChange={(e) => change({ age: e.currentTarget.value })} />
          </Group>
          {counts && (
            <div data-testid="manager-counts" style={{ display: "grid", gap: 6, marginBottom: 12 }}>
              <Group gap="xs" aria-label="Groups by status">
                {MANAGED_STATUSES.map((s) => chip(`chip-status-${s}`, `${words(s)} ${counts.by_status[s] ?? 0}`, filters.status === s,
                  () => change({ status: filters.status === s ? "" : s })))}
              </Group>
              <Group gap="xs" aria-label="Groups by feed">
                {counts.by_feed.map((c) => chip(`chip-feed-${c.feed_code}`, `${c.feed_code} ${c.groups}`, filters.feed === c.feed_id,
                  () => change({ feed: filters.feed === c.feed_id ? "" : c.feed_id })))}
              </Group>
              <Group gap="xs" aria-label="Groups by rule">
                {counts.by_rule.map((c) => chip(`chip-rule-${c.rule_key}`, `${c.rule_key} ${c.groups}`, filters.rule === c.rule_key,
                  () => change({ rule: filters.rule === c.rule_key ? "" : c.rule_key })))}
              </Group>
            </div>
          )}
          {results.length > 0 && ( // whatever the list says now: an action can leave it empty
            <ul data-testid="manager-results" role="status" style={{ margin: "0 0 12px", paddingLeft: 30 }}>
              {results.map((r) => (
                <li key={r.loadId} data-testid="manager-result" data-ok={r.ok ? "true" : "false"}>
                  <strong>{r.feed}</strong>: {r.text}
                </li>
              ))}
            </ul>
          )}
          {answer.outcome === "no_exceptions" && (
            <Text data-testid="manager-empty" mb="sm">
              {answer.reason === "no_held_load_has_exceptions" ? "No held load has exceptions. There is nothing to fix."
                : "No group matches these filters. Resolved groups and groups of a load released by a rerun are shown when you choose their status."}
            </Text>
          )}
          {answer.outcome === "feed_not_found" && <Text data-testid="manager-empty" mb="sm">No feed matches “{answer.feed}”.</Text>}
          {answer.outcome === "exceptions_found" && (
            <SectionCard title="Exception groups" bare>
              <div data-testid="manager-selection" style={{ padding: "0 12px 8px" }}>
                <label style={{ display: "inline-flex", gap: 6, alignItems: "center", marginRight: 12 }}>
                  <input type="checkbox" aria-label="Select all groups on this page"
                         checked={groups.length > 0 && chosen.length === groups.length}
                         onChange={(e) => { const on = e.currentTarget.checked; setSelected(on ? Object.fromEntries(groups.map((g) => [keyOf(g), true])) : {}); }} />
                  Select all on this page
                </label>
                <Text component="span" size="sm">
                  {chosen.length === 0 ? "No group selected." : `${plural(chosen.length, "group")} selected in ${plural(byLoad.size, "load")}. `}
                  {chosen.length > 0 && "Propose fixes covers every open group of each load, not only the selected groups."}
                </Text>
              </div>
              <Group gap="sm" px="sm" pb="sm" align="end">
                {steward && <Button disabled={busy || refreshing || chosen.length === 0} onClick={() => void run("propose")}>Propose fixes</Button>}
                {decider && <Button disabled={busy || refreshing || chosen.length === 0} onClick={() => void run("approve")}>Approve selected fixes</Button>}
                {steward && (
                  <>
                    <TextInput label="Reason for the rerun" value={reason} onChange={(e) => setReason(e.currentTarget.value)} />
                    <Button variant="default" disabled={busy || refreshing || chosen.length === 0 || !reason.trim()} onClick={() => void run("rerun")}>
                      Rerun held load</Button>
                    <Text size="sm" className="muted" data-testid="manager-rerun-hint">
                      Approved fixes make a group resolved, and resolved groups are hidden: to rerun, choose the resolved chip and select its groups.
                    </Text>
                  </>
                )}
                {!decider && <Text size="sm" className="muted" data-testid="manager-read-only">
                  Proposing fixes and rerunning is for the exception manager; approving is for the exception manager, then the data owner for a waiver.</Text>}
              </Group>
              <DataGrid rows={groups} columns={columns} rowKey={keyOf} pageSize={Math.max(25, groups.length)} filters={false}
                        showPagination={false} aria-label="Exception groups" data-testid="manager-table"
                        rowProps={(g) => ({
                          "data-testid": `manager-group-${g.load_id}-${g.group_key}`, style: { cursor: "pointer" }, tabIndex: 0,
                          onClick: () => setDetail(g),
                          onKeyDown: (e) => { if (e.key === "Enter") setDetail(g); },
                        })} />
              <Group gap="sm" p="sm" align="center" data-testid="manager-page">
                <Button size="xs" variant="default" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous page</Button>
                <Text size="sm">Page {page} of {pages} · {plural(answer.total, "group")}</Text>
                <Button size="xs" variant="default" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next page</Button>
              </Group>
            </SectionCard>
          )}
        </>
      )}
      <Drawer opened={detail !== null} onClose={() => setDetail(null)} position="right" size="xl" transitionProps={{ duration: 0 }}
              title={detail ? <span><code>{detail.rule_key}</code> · {detail.feed_code}</span> : ""}>
        {detail && <Detail group={detail} devUser={devUser} name={name} />}
      </Drawer>
    </section>
  );
}
