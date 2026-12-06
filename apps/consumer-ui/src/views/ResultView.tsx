import { Alert, Button, Text, TextInput, Title } from "@mantine/core";
import { useState } from "react";
import DataGrid from "../../../ui-shared/DataGrid";
import {
  describeError, describeRefusal, downloadRun, Refused, resultPage, saveQuery,
  type FileKind, type QueryResult, type QuerySpec, type ResultPage,
} from "../api";
import { formatUtc } from "../format";

type Props = {
  code: string;
  devUser: string;
  result: QueryResult;
  spec: QuerySpec; // the spec as it ran
  proposalId: string | null; // the proposal that run decided, if any
  stale: boolean; // the chips were edited after this result
  saved: { id: string; name: string; version: number } | null; // a result opened from a saved query
};

type Row = { index: number; row: unknown[] };
const NUMERIC = new Set(["integer", "decimal"]);

// The result of one run (phase 7.27, S4): the count, the release it was run on, a page of rows read from the server against that run,
// both downloads, and Save query. Mount it with key={run_id}: a new run is a new result.
export default function ResultView({ code, devUser, result, spec, proposalId, stale, saved }: Props) {
  const [page, setPage] = useState<ResultPage>(result.page);
  const [matched, setMatched] = useState(result.rows_matched);
  const [pageError, setPageError] = useState<string | null>(null);
  const [fileBusy, setFileBusy] = useState(false);
  const [fileError, setFileError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [name, setName] = useState("");
  const [saveError, setSaveError] = useState<string | null>(null);
  const [savedAs, setSavedAs] = useState<string | null>(null);
  const empty = matched === 0;
  const end = page.offset + page.rows.length;

  async function go(offset: number) {
    setPageError(null);
    try {
      const next = await resultPage(result.run_id, offset, page.limit, devUser);
      setPage(next.page);
      setMatched(next.rows_matched);
    } catch (err) {
      setPageError(err instanceof Refused ? describeRefusal(err.detail) : describeError(err));
    }
  }

  async function download(kind: FileKind) {
    setFileBusy(true);
    setFileError(null);
    try { await downloadRun(result.run_id, code, kind, devUser); }
    catch (err) { setFileError(err instanceof Refused ? describeRefusal(err.detail) : describeError(err)); }
    finally { setFileBusy(false); }
  }

  async function save() {
    if (!name.trim()) {
      setSaveError("A saved query needs a name.");
      return;
    }
    setSaveError(null);
    try {
      const made = await saveQuery({ product_code: code, name: name.trim(), spec, ...(proposalId ? { proposal_id: proposalId } : {}) }, devUser);
      setSavedAs(made.name);
      setSaving(false);
    } catch (err) {
      setSaveError(err instanceof Refused ? describeRefusal(err.detail) : describeError(err));
    }
  }

  return (
    <section className="query-result" data-testid="query-result" aria-labelledby="result-heading">
      <Title order={3} id="result-heading">Result</Title>
      {saved && <Text size="sm" data-testid="result-saved">Result of "{saved.name}", version {saved.version}</Text>}
      <Text role="status" data-testid="result-count" fw={600}>
        {matched === 1 ? "1 row matches" : `${matched} rows match`} of {result.rows_total} in the table
      </Text>
      <Text size="sm" className="muted" data-testid="result-asof">
        As of the release of {formatUtc(result.as_of.released_at)} (load {result.as_of.load_id.slice(0, 8)})
      </Text>
      {stale && <span className="amz-chip amz-chip-attention">Out of date: press Show result</span>}
      {result.dropped.length > 0 && <Alert color="var(--amz-info)" data-testid="result-dropped">
        Ran without: {result.dropped.join(", ")}. A filter on a removed column is dropped too, so more rows may match.
      </Alert>}

      <div className="query-actions">
        <Button data-testid="result-csv" variant="default" disabled={empty || fileBusy} onClick={() => void download("csv")}>Download CSV</Button>
        <Button data-testid="result-xlsx" variant="default" disabled={empty || fileBusy} onClick={() => void download("xlsx")}>Download Excel</Button>
        <Button data-testid="result-json" variant="default" disabled={empty || fileBusy} onClick={() => void download("json")}>Download JSON</Button>
        <Button data-testid="result-txt" variant="default" disabled={empty || fileBusy} onClick={() => void download("txt")}>Download text</Button>
        <Button data-testid="result-save" variant="default" onClick={() => setSaving(true)} disabled={saving}>
          {saved ? "Save as new query" : "Save query"}</Button>
      </div>
      {fileBusy && <Text role="status" size="sm">Preparing the file...</Text>}
      {fileError && <Alert role="alert" color="var(--amz-info)">{fileError}</Alert>}

      {saving && <div className="query-editor">
        <TextInput label="Name" data-testid="save-name" value={name} maxLength={80} onChange={(e) => setName(e.currentTarget.value)} />
        {saveError && <Text role="alert" size="sm" className="bad">{saveError}</Text>}
        <div className="query-actions">
          <Button size="xs" data-testid="save-confirm" onClick={() => void save()}>Save</Button>
          <Button size="xs" variant="default" onClick={() => { setSaving(false); setSaveError(null); }}>Cancel</Button>
        </div>
      </div>}
      {savedAs && <Text role="status" data-testid="save-done">Saved as "{savedAs}". It is in <a href="#/saved">My saved queries</a>.</Text>}

      {empty ? <div className="empty" data-testid="result-empty">No rows match. Try removing a filter.</div> : <>
        <DataGrid<Row> rows={page.rows.map((row, index) => ({ index, row }))} rowKey={(r) => r.index} pageSize={page.limit}
          filters={false} sortable={false} showPagination={false} aria-label="Query result" data-testid="result-grid"
          emptyMessage="No rows on this page."
          columns={page.columns.map((label, i) => ({
            key: `${i}-${label}`, label, numeric: NUMERIC.has(page.data_types[i]),
            value: (r) => (r.row[i] == null ? "" : String(r.row[i])),
          }))} />
        <div className="query-actions" data-testid="result-pages">
          <Button size="xs" variant="default" aria-label="Previous page" data-testid="result-prev" disabled={page.offset === 0}
            onClick={() => void go(Math.max(0, page.offset - page.limit))}>Previous</Button>
          <Text size="sm">Rows {page.offset + 1} to {end} of {matched}</Text>
          <Button size="xs" variant="default" aria-label="Next page" data-testid="result-next" disabled={end >= matched}
            onClick={() => void go(page.offset + page.limit)}>Next</Button>
        </div>
        {pageError && <Alert role="alert" color="var(--amz-info)">{pageError} <Button size="xs" variant="default" onClick={() => void go(page.offset)}>Try again</Button></Alert>}
      </>}
    </section>
  );
}
