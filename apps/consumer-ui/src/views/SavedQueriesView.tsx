import { Alert, Button, Modal, Text, Title } from "@mantine/core";
import { useEffect, useState } from "react";
import DataGrid from "../../../ui-shared/DataGrid";
import { LoadingSkeleton, StatusChip } from "../../../ui-shared/phase711";
import {
  archiveSaved, describeError, describeRefusal, listSaved, Refused, runSaved,
  type QueryResult, type QuerySpec, type RemovedColumn, type SavedQuery,
} from "../api";
import { formatUtc } from "../format";
import ApiKeysPanel from "./ApiKeysPanel";
import ResultView from "./ResultView";

// What a saved query that ran without a removed column would be saved as, if the user saves it as a new query.
function without(spec: QuerySpec, gone: string[]): QuerySpec {
  return { columns: spec.columns.filter((c) => !gone.includes(c)), filters: spec.filters.filter((f) => !gone.includes(f.column)),
           sort: spec.sort.filter((s) => !gone.includes(s.column)) };
}

const BLOCKED = new Set(["not_entitled", "product_gone", "no_released_data"]);
const STATUS_TEXT: Record<string, string> = {
  product_gone: "This product no longer exists.",
  no_released_data: "No data has been released for this product yet.",
};

// My saved queries (phase 7.27, S5): Run on latest data, Edit (a new version), Archive (final; it stays in the audit).
export default function SavedQueriesView({ devUser }: { devUser: string }) {
  const [rows, setRows] = useState<SavedQuery[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [shown, setShown] = useState<{ row: SavedQuery; result: QueryResult } | null>(null);
  const [removed, setRemoved] = useState<{ row: SavedQuery; columns: RemovedColumn[] } | null>(null);
  const [confirm, setConfirm] = useState<SavedQuery | null>(null);
  const [archived, setArchived] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [apiFor, setApiFor] = useState<SavedQuery | null>(null); // Save as API (phase 7.34)

  useEffect(() => {
    if (!devUser) return;
    listSaved(devUser).then(setRows).catch((err: unknown) => setError(describeError(err)));
  }, [devUser]);

  async function run(row: SavedQuery, drop: string[]) {
    setBusy(true);
    setMessage(null);
    try {
      const result = await runSaved(row.id, drop, devUser);
      setShown({ row, result });
      setRemoved(null);
    } catch (err) {
      if (err instanceof Refused && err.detail.outcome === "columns_removed") setRemoved({ row, columns: err.detail.columns ?? [] });
      else setMessage(err instanceof Refused ? describeRefusal(err.detail) : describeError(err));
    } finally {
      setBusy(false);
    }
  }

  async function archive(row: SavedQuery) {
    setConfirm(null);
    try {
      await archiveSaved(row.id, devUser);
      setRows((all) => (all ?? []).filter((r) => r.id !== row.id));
      if (shown?.row.id === row.id) setShown(null);
      if (apiFor?.id === row.id) setApiFor(null);
      setArchived(row.name);
    } catch (err) {
      setMessage(err instanceof Refused ? describeRefusal(err.detail) : describeError(err));
    }
  }

  return (
    <section className="saved-page">
      <Title order={1}>My saved queries</Title>
      {error && <div className="amz-error"><Text className="bad" role="alert">{error}</Text></div>}
      {!rows && !error && <LoadingSkeleton label="Loading your saved queries..." />}
      {message && <Alert role="alert" color="var(--amz-info)">{message}</Alert>}
      {archived && <Text role="status">Archived "{archived}".</Text>}
      {rows && rows.length === 0 && <div className="empty" data-testid="saved-empty">
        You have no saved queries yet. Open a product, choose Ask for a part and press Save query. Find a product in the <a href="#/catalogue">catalogue</a>.
      </div>}
      {rows && rows.length > 0 && <DataGrid<SavedQuery> rows={rows} rowKey={(r) => r.id} pageSize={50} filters={false} sortable={false}
        showPagination={false} aria-label="My saved queries" data-testid="saved-list" rowProps={(r) => ({ "data-testid": `saved-row-${r.id}` })}
        columns={[
          { key: "name", label: "Name", value: (r) => r.name, render: (r) => <div>
              <strong>{r.name}</strong>
              {r.status === "columns_removed" && <div data-testid={`saved-removed-${r.id}`}><StatusChip tone="attention">Column removed: {r.removed.join(", ")}</StatusChip></div>}
              {r.status === "not_entitled" && <Text size="sm">{r.route ?? "Access has not been granted to this product."}</Text>}
              {STATUS_TEXT[r.status] && <Text size="sm">{STATUS_TEXT[r.status]}</Text>}
            </div> },
          { key: "product", label: "Product", value: (r) => r.product_code, render: (r) => <a href={`#/product/${r.product_code}`}>{r.product_code}</a> },
          { key: "asks", label: "Asks for", value: (r) => r.asks_for },
          { key: "version", label: "Version", value: (r) => `v${r.version}` },
          { key: "last", label: "Last run", value: (r) => (r.last_run_at ? formatUtc(r.last_run_at) : "Never") },
          { key: "actions", label: "Actions", value: () => "", render: (r) => <div className="query-actions">
              <Button size="xs" data-testid="saved-run" disabled={busy || BLOCKED.has(r.status)} onClick={() => void run(r, [])}>
                Run on latest data</Button>
              {!BLOCKED.has(r.status) && <a className="query-link" data-testid="saved-edit"
                href={`#/product/${r.product_code}/edit/${r.id}`}>Edit</a>}
              <Button size="xs" variant="default" data-testid="saved-api" aria-expanded={apiFor?.id === r.id}
                onClick={() => setApiFor(apiFor?.id === r.id ? null : r)}>API</Button>
              <Button size="xs" variant="default" data-testid="saved-archive" onClick={() => setConfirm(r)}>Archive</Button>
            </div> },
        ]} emptyMessage="" />}

      {removed && <Alert color="var(--amz-info)" role="alert" data-testid="saved-removed" title={`"${removed.row.name}" has lost a column`}>
        <Text size="sm">These columns are not in {removed.row.product_code} any more: {removed.columns.map((c) =>
          `${c.label}${c.in_filter ? " (also used in a filter)" : c.in_sort ? " (also used in a sort)" : ""}`).join(", ")}.</Text>
        <Text size="sm">It can run without them, so more rows may match.</Text>
        <div className="query-actions">
          <Button size="xs" data-testid="saved-run-without" disabled={busy}
            onClick={() => void run(removed.row, removed.columns.map((c) => c.key))}>Run without them</Button>
          <Button size="xs" variant="default" onClick={() => setRemoved(null)}>Cancel</Button>
        </div>
      </Alert>}

      {apiFor && <ApiKeysPanel key={apiFor.id} row={apiFor} devUser={devUser} />}

      {shown && <ResultView key={shown.result.run_id} code={shown.row.product_code} devUser={devUser} result={shown.result}
        spec={without(shown.row.spec, shown.result.dropped)} proposalId={null} stale={false}
        saved={{ id: shown.row.id, name: shown.row.name, version: shown.row.version }} />}

      <Modal opened={confirm !== null} onClose={() => setConfirm(null)} title={confirm ? `Archive "${confirm.name}"?` : ""}
        transitionProps={{ duration: 0 }}>
        <Text size="sm">It disappears from this list. Its past runs stay in the audit.</Text>
        <div className="query-actions">
          <Button onClick={() => confirm && void archive(confirm)}>Archive</Button>
          <Button variant="default" onClick={() => setConfirm(null)}>Cancel</Button>
        </div>
      </Modal>
    </section>
  );
}
