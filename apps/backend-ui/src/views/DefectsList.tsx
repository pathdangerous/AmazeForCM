import { Button, NativeSelect, Table, Text, TextInput } from "@mantine/core";
import { useCallback, useEffect, useState } from "react";
import { describeError, words, type DefectSourceKind, type DefectStatus } from "../api";
import { NO_FILTERS, SOURCE_WORDS, getDefects, type DefectFilters, type DefectsAnswer } from "../defectsApi";
import { Flags, SeverityChip, StatusChip, day, nameOf } from "./defectBits";

// Phase 7.25, T5: the list of defects, its chips and its filters (plan docs/plans/phase-7.25.md, assumptions 12 and 18). The chips
// count every defect whatever the filters say; pressing one filters by it. `feedId` fixes the feed (the feed page's Defects tab).
const STATUSES: DefectStatus[] = ["open", "assigned", "in_progress", "fixed", "verified", "closed", "rejected", "duplicate", "wont_fix"];
const SEVERITIES = ["critical", "high", "medium", "low"] as const;

export default function DefectsList({ devUser, people, feedId, refresh = 0 }: {
  devUser: string; people: Record<string, string>; feedId?: string; refresh?: number;
}) {
  const [filters, setFilters] = useState<DefectFilters>(NO_FILTERS);
  const [page, setPage] = useState(1);
  const [answer, setAnswer] = useState<DefectsAnswer | null>(null);
  const [error, setError] = useState<string | null>(null);
  const scoped = feedId ? { ...filters, feed: feedId } : filters;

  const load = useCallback(() => getDefects(scoped, page, devUser).then((a) => { setAnswer(a); setError(null); })
    .catch((err: unknown) => setError(describeError(err))),
  // eslint-disable-next-line react-hooks/exhaustive-deps
  [JSON.stringify(scoped), page, devUser]);
  useEffect(() => { void load(); }, [load, refresh]);

  const set = (patch: Partial<DefectFilters>) => { setFilters({ ...filters, ...patch }); setPage(1); };
  const counts = answer?.counts;
  const pages = answer?.outcome === "defects_found" ? Math.max(1, Math.ceil(answer.total / answer.page_size)) : 1;

  return (
    <div data-testid="defects-list">
      {error && <Text role="alert" className="bad">{error}</Text>}
      {counts && (
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", margin: "4px 0 8px" }} aria-label="Counts">
          <Button size="compact-xs" variant={filters.status === "active" ? "filled" : "default"} data-testid="chip-status-active"
                  aria-pressed={filters.status === "active"} onClick={() => set({ status: "active" })}>{`active ${counts.active}`}</Button>
          {STATUSES.map((s) => (
            <Button key={s} size="compact-xs" variant={filters.status === s ? "filled" : "default"} data-testid={`chip-status-${s}`}
                    aria-pressed={filters.status === s} onClick={() => set({ status: s })}>{`${words(s)} ${counts.by_status[s] ?? 0}`}</Button>
          ))}
          {SEVERITIES.map((s) => (
            <Button key={s} size="compact-xs" variant={filters.severity === s ? "filled" : "default"} data-testid={`chip-severity-${s}`}
                    aria-pressed={filters.severity === s}
                    onClick={() => set({ severity: filters.severity === s ? "" : s })}>{`${s} (active) ${counts.by_severity[s]}`}</Button>
          ))}
          <span className={`amz-chip amz-chip-${counts.overdue > 0 ? "attention" : "neutral"}`} data-testid="count-overdue">
            {`overdue ${counts.overdue}`}</span>
        </div>
      )}
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "end" }}>
        <NativeSelect label="Status" value={filters.status} onChange={(e) => set({ status: e.currentTarget.value })}
                      data={[{ value: "", label: "Any status" }, { value: "active", label: "Active (not closed or ended)" },
                        ...STATUSES.map((s) => ({ value: s, label: words(s) }))]} />
        <NativeSelect label="Severity" value={filters.severity} onChange={(e) => set({ severity: e.currentTarget.value })}
                      data={[{ value: "", label: "Any severity" }, ...SEVERITIES.map((s) => ({ value: s, label: s }))]} />
        <NativeSelect label="Source" value={filters.source} onChange={(e) => set({ source: e.currentTarget.value })}
                      data={[{ value: "", label: "Any source" },
                        ...(Object.keys(SOURCE_WORDS) as DefectSourceKind[]).map((k) => ({ value: k, label: SOURCE_WORDS[k] }))]} />
        <NativeSelect label="Assignee" value={filters.assignee} onChange={(e) => set({ assignee: e.currentTarget.value })}
                      data={[{ value: "", label: "Anyone" }, ...Object.entries(people).map(([id, name]) => ({ value: id, label: name }))]} />
        {!feedId && <TextInput label="Feed" placeholder="code or id" value={filters.feed} w={150}
                               onChange={(e) => set({ feed: e.currentTarget.value })} />}
        <TextInput label="Older than (days)" value={filters.age} w={130} inputMode="numeric"
                   onChange={(e) => set({ age: e.currentTarget.value.replace(/[^0-9]/g, "") })} />
      </div>
      {answer?.outcome === "no_defects" && (
        <Text mt="sm" className="muted" data-testid="defects-none">
          {answer.reason === "no_defects_raised" ? "No defect has been raised yet." : "No defect matches these filters."}
        </Text>
      )}
      {answer?.outcome === "defects_found" && (
        <>
          <Text size="xs" className="muted" mt="xs" data-testid="defects-sla">
            SLA by severity: {Object.entries(answer.sla_days).map(([s, d]) => `${s} ${d} day${d === 1 ? "" : "s"}`).join(", ")}.
            {" "}{answer.total} defect{answer.total === 1 ? "" : "s"}.
          </Text>
          <Table.ScrollContainer minWidth={900}>
            <Table data-testid="defects-table" verticalSpacing="xs">
              <Table.Thead>
                <Table.Tr><Table.Th>Defect</Table.Th><Table.Th>Severity</Table.Th><Table.Th>Status</Table.Th><Table.Th>Source</Table.Th>
                  <Table.Th>Feed</Table.Th><Table.Th>Assignee</Table.Th><Table.Th>Due</Table.Th><Table.Th>Age</Table.Th></Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {answer.defects.map((d) => (
                  <Table.Tr key={d.id} data-testid={`defect-row-${d.number}`}>
                    <Table.Td><a href={`#/defects/${d.id}`}><strong>{d.number}</strong></a><div>{d.title}</div></Table.Td>
                    <Table.Td><SeverityChip severity={d.severity} /></Table.Td>
                    <Table.Td><StatusChip status={d.status} /> <Flags row={d} /></Table.Td>
                    <Table.Td>{SOURCE_WORDS[d.source_kind]}</Table.Td>
                    <Table.Td>{d.feed_id && d.feed_code ? <a href={`#/feed/${d.feed_id}`}>{d.feed_code}</a> : d.feed_code ?? <span className="muted">none</span>}</Table.Td>
                    <Table.Td>{nameOf(people, d.assignee)}</Table.Td>
                    <Table.Td>{day(d.due_at)}</Table.Td>
                    <Table.Td>{d.age_days} d</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
          {pages > 1 && (
            <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
              <Button size="xs" variant="default" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous page</Button>
              <Text size="sm">Page {page} of {pages}</Text>
              <Button size="xs" variant="default" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next page</Button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
