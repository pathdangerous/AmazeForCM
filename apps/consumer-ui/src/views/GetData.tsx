import { Alert, Button, Text, TextInput } from "@mantine/core";
import { useEffect, useRef, useState } from "react";
import { LoadingSkeleton, SectionCard } from "../../../ui-shared/phase711";
import {
  describeError, describeRefusal, downloadWhole, newVersion, queryForm, Refused, runQuery,
  type FileKind, type ProductPage, type QueryForm, type QueryResult, type QuerySpec, type SavedQuery,
} from "../api";
import { formatUtc } from "../format";
import QueryBuilder from "./QueryBuilder";
import ResultView from "./ResultView";

type Props = {
  page: ProductPage;
  devUser: string;
  edit?: SavedQuery | null; // editing a saved query: the builder starts from its chips, and Save writes its next version
};

type Ran = { result: QueryResult; spec: QuerySpec; proposalId: string | null };

// "Get this data" (phase 7.27, S2): the whole table, or ask for a part. Whole table never calls the server until a button is
// pressed; the builder's form is fetched the first time the part is chosen.
export default function GetData({ page, devUser, edit = null }: Props) {
  const [mode, setMode] = useState<"whole" | "part">(edit ? "part" : "whole");
  const [form, setForm] = useState<QueryForm | null>(null);
  const [formMessage, setFormMessage] = useState<string | null>(null);
  const [ran, setRan] = useState<Ran | null>(null);
  const [stale, setStale] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [limitHit, setLimitHit] = useState(false);
  const [name, setName] = useState(edit?.name ?? "");
  const [current, setCurrent] = useState<QuerySpec | null>(edit?.spec ?? null);
  const asked = useRef(false);
  const whole: QuerySpec = { columns: page.columns, filters: [], sort: [] };
  const rows = page.freshness?.rows ?? 0;

  useEffect(() => {
    if (mode !== "part" || asked.current) return;
    asked.current = true;
    queryForm(page.code, devUser).then(setForm).catch((err: unknown) =>
      setFormMessage(err instanceof Refused ? describeRefusal(err.detail) : describeError(err)));
  }, [mode, page.code, devUser]);

  function failed(err: unknown) {
    if (err instanceof Refused) {
      setLimitHit(err.detail.outcome === "too_many_rows");
      setMessage(describeRefusal(err.detail));
    } else {
      setLimitHit(false);
      setMessage(describeError(err));
    }
  }

  async function showTable() {
    setBusy(true);
    setMessage(null);
    try {
      setRan({ result: await runQuery(page.code, whole, null, devUser), spec: whole, proposalId: null });
      setStale(false);
    } catch (err) { failed(err); }
    finally { setBusy(false); }
  }

  async function download(kind: FileKind) {
    setBusy(true);
    setMessage(null);
    try { await downloadWhole(page.code, kind, devUser); }
    catch (err) { failed(err); }
    finally { setBusy(false); }
  }

  async function saveVersion() {
    if (!edit || !current) return;
    setBusy(true);
    setMessage(null);
    try {
      await newVersion(edit.id, { name: name.trim() || edit.name, spec: current }, devUser);
      window.location.hash = "#/saved";
    } catch (err) { failed(err); }
    finally { setBusy(false); }
  }

  return (
    <SectionCard title="Get this data" className="get-data">
      <div id="get-data" data-testid="get-data">
        <fieldset className="get-choice">
          <legend>How much do you need?</legend>
          <label><input type="radio" name="get-mode" value="whole" data-testid="get-mode-whole" checked={mode === "whole"}
            onChange={() => setMode("whole")} /> Whole table</label>
          <label><input type="radio" name="get-mode" value="part" data-testid="get-mode-part" checked={mode === "part"}
            onChange={() => setMode("part")} /> Ask for a part</label>
        </fieldset>

        {mode === "whole" && <div data-testid="get-whole">
          <Text>All {rows} rows and {page.columns.length} columns of the release of {page.freshness ? formatUtc(page.freshness.released_at) : "—"}.</Text>
          <div className="query-actions">
            <Button data-testid="whole-show" disabled={busy} onClick={() => void showTable()}>Show table</Button>
            <Button data-testid="whole-csv" variant="default" disabled={busy} onClick={() => void download("csv")}>Download CSV</Button>
            <Button data-testid="whole-xlsx" variant="default" disabled={busy} onClick={() => void download("xlsx")}>Download Excel</Button>
            <Button data-testid="whole-json" variant="default" disabled={busy} onClick={() => void download("json")}>Download JSON</Button>
            <Button data-testid="whole-txt" variant="default" disabled={busy} onClick={() => void download("txt")}>Download text</Button>
          </div>
        </div>}

        {mode === "part" && <div data-testid="get-part">
          {formMessage && <Alert role="alert" color="var(--amz-info)">{formMessage}</Alert>}
          {!form && !formMessage && <LoadingSkeleton label="Loading the columns..." />}
          {form && <>
            {edit && <TextInput label="Query name" value={name} maxLength={80} onChange={(e) => setName(e.currentTarget.value)} />}
            <QueryBuilder code={page.code} devUser={devUser} form={form} initial={edit?.spec}
              onRun={(result, spec, proposalId) => { setRan({ result, spec, proposalId }); setStale(false); }}
              onEdited={() => setStale(true)} onSpec={setCurrent} />
            {edit && <div className="query-actions">
              <Button disabled={busy || !current} onClick={() => void saveVersion()}>Save as version {edit.version + 1}</Button>
              <Button variant="default" onClick={() => { window.location.hash = "#/saved"; }}>Cancel</Button>
            </div>}
          </>}
        </div>}

        {busy && <Text role="status" size="sm">Preparing the file...</Text>}
        {message && <Alert role="alert" color="var(--amz-info)" data-testid="get-limit">
          {message}
          {limitHit && <div className="query-actions"><Button size="xs" onClick={() => { setMode("part"); setMessage(null); }}>Ask for a part</Button></div>}
        </Alert>}
        {ran && <ResultView key={ran.result.run_id} code={page.code} devUser={devUser} result={ran.result} spec={ran.spec}
          proposalId={ran.proposalId} stale={stale} saved={null} />}
      </div>
    </SectionCard>
  );
}
