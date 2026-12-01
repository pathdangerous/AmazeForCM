import { Alert, Button, NativeSelect, Text, Textarea, Title } from "@mantine/core";
import { useEffect, useRef, useState } from "react";
import {
  ApiError, describeError, describeRefusal, proposeQuery, Refused, runQuery, startOver,
  type Filter, type QueryForm, type QueryResult, type QuerySpec, type SortKey,
} from "../api";
import FilterEditor, { filterText } from "./FilterEditor";

const REQUEST_LENGTH = 500;

type Props = {
  code: string;
  devUser: string;
  form: QueryForm;
  initial?: QuerySpec; // an edit of a saved query starts from its spec
  onRun: (result: QueryResult, spec: QuerySpec, proposalId: string | null) => void;
  onEdited?: () => void; // a chip changed: a result shown earlier is out of date
  onSpec?: (spec: QuerySpec | null) => void; // the spec as the chips stand now (null: none yet)
};

const wholeSpec = (form: QueryForm): QuerySpec => ({ columns: form.columns.map((c) => c.key), filters: [], sort: [] });

// The query builder (phase 7.27, S3): a request in words, the assistant's proposed query as chips the person edits, and Show result.
// Nothing runs until the person presses it: what runs is the spec as it stands in the chips.
export default function QueryBuilder({ code, devUser, form, initial, onRun, onEdited, onSpec }: Props) {
  const [request, setRequest] = useState("");
  const [spec, setSpec] = useState<QuerySpec | null>(initial ?? null);
  const [proposed, setProposed] = useState(false); // the chips began as the assistant's proposal
  const [proposalId, setProposalId] = useState<string | null>(null); // a proposal not yet run
  const [notes, setNotes] = useState<string[]>([]);
  const [busy, setBusy] = useState<"build" | "run" | null>(null);
  const [editing, setEditing] = useState<number | "new" | null>(null);
  const [filterErrors, setFilterErrors] = useState<Record<number, string>>({});
  const [groupError, setGroupError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [dirty, setDirty] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [sortColumn, setSortColumn] = useState("");
  const [sortDirection, setSortDirection] = useState<"asc" | "desc">("asc");
  const myself = useRef<HTMLButtonElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { onSpec?.(spec); }, [spec]); // eslint-disable-line react-hooks/exhaustive-deps
  const label = (key: string) => form.columns.find((c) => c.key === key)?.label ?? key;

  function clearErrors() {
    setFilterErrors({});
    setGroupError(null);
    setMessage(null);
  }

  function change(next: QuerySpec) {
    setSpec(next);
    setDirty(true);
    clearErrors();
    onEdited?.();
  }

  function begin(next: QuerySpec, fromAssistant: boolean) {
    setSpec(next);
    setProposed(fromAssistant);
    setDirty(false);
    setEditing(null);
    clearErrors();
    setTimeout(() => heading.current?.focus(), 0);
  }

  async function build() {
    setBusy("build");
    clearErrors();
    try {
      const answer = await proposeQuery(code, request.trim(), devUser);
      setProposalId(answer.proposal_id);
      setNotes(answer.notes);
      begin(answer.spec, true);
    } catch (err) {
      if (err instanceof ApiError && err.status === 503) {
        setMessage("The query assistant is not available. You can build the query yourself.");
        setTimeout(() => myself.current?.focus(), 0);
      } else setMessage(err instanceof Refused ? describeRefusal(err.detail) : describeError(err));
    } finally {
      setBusy(null);
    }
  }

  function buildMyself() {
    setProposalId(null);
    setNotes([]);
    begin(wholeSpec(form), false);
  }

  async function show() {
    if (!spec) return;
    setBusy("run");
    clearErrors();
    try {
      const result = await runQuery(code, spec, proposalId, devUser);
      setProposalId(null); // the proposal is decided by that run; a later run of edited chips goes by hand
      setDirty(false);
      onRun(result, spec, proposalId);
    } catch (err) {
      if (!(err instanceof Refused)) setMessage(describeError(err));
      else {
        const d = err.detail;
        const sentence = describeRefusal(d);
        if ((d.outcome === "bad_value" || d.outcome === "bad_operator_for_type" || (d.outcome === "unknown_column" && d.where === "filter"))
            && d.index !== undefined) setFilterErrors({ [d.index]: sentence });
        else if (d.outcome === "bad_spec" || d.outcome === "unknown_column") setGroupError(sentence);
        else setMessage(sentence);
      }
    } finally {
      setBusy(null);
    }
  }

  async function reset() {
    if (dirty && !confirming) {
      setConfirming(true);
      return;
    }
    setConfirming(false);
    if (proposalId) {
      try { await startOver(code, proposalId, devUser); } catch { /* the proposal stays pending; nothing else depends on it */ }
    }
    setSpec(null);
    setProposalId(null);
    setProposed(false);
    setNotes([]);
    setDirty(false);
    setEditing(null);
    clearErrors();
  }

  const remaining = form.columns.filter((c) => spec && !spec.columns.includes(c.key));
  const errors = Object.entries(filterErrors);
  return (
    <div className="query-builder">
      <Textarea label="Describe the part you need" value={request} maxLength={REQUEST_LENGTH} rows={3} data-testid="query-request"
        placeholder="For example: US technology stocks with P/E above 20: ticker, name, sector, P/E"
        onChange={(e) => setRequest(e.currentTarget.value)} />
      <Text size="xs" className="muted">{request.length} / {REQUEST_LENGTH}</Text>
      <div className="query-actions">
        <Button data-testid="query-build" disabled={!request.trim() || busy !== null} onClick={() => void build()}>Build my query</Button>
        <Button data-testid="query-myself" variant="default" ref={myself} disabled={busy !== null} onClick={buildMyself}>Build it myself</Button>
      </div>
      {busy === "build" && <Text role="status" size="sm">Building your query...</Text>}
      {message && <Alert role="alert" color="var(--amz-info)">{message}</Alert>}

      {spec && <section className="query-proposal" data-testid="query-proposal" aria-labelledby="query-heading">
        <Title order={3} id="query-heading" tabIndex={-1} ref={heading}>{proposed ? "Proposed query" : "Your query"}</Title>
        {proposed && <Text size="sm">Proposed by the query assistant. Nothing runs until you press Show result.</Text>}
        {notes.length > 0 && <Alert role="status" color="var(--amz-info)" title="Not applied" data-testid="query-notes">
          {notes.map((n) => <Text key={n} size="sm">{n}</Text>)}
        </Alert>}

        <div role="group" aria-label="Columns" className="query-group" data-testid="chips-columns">
          <Text fw={600} size="sm">Columns</Text>
          <div className="chip-row">
            {form.columns.filter((c) => spec.columns.includes(c.key)).map((c) => (
              <span className="amz-chip amz-chip-neutral query-chip" key={c.key}>{c.label}
                <button type="button" className="chip-x" aria-label={`Remove column ${c.label}`} disabled={spec.columns.length === 1}
                  title={spec.columns.length === 1 ? "A query needs at least one column" : undefined}
                  onClick={() => change({ ...spec, columns: spec.columns.filter((k) => k !== c.key) })}>×</button>
              </span>))}
          </div>
          {remaining.length > 0 && <NativeSelect label="Add column" value="" onChange={(e) => e.currentTarget.value
            && change({ ...spec, columns: [...spec.columns, e.currentTarget.value] })}
            data={[{ value: "", label: "Add a column..." }, ...remaining.map((c) => ({ value: c.key, label: `${c.label} (${c.data_type})` }))]} />}
        </div>

        <div role="group" aria-label="Filters" className="query-group" data-testid="chips-filters">
          <Text fw={600} size="sm">Filters</Text>
          <div className="chip-row">
            {spec.filters.map((f, i) => {
              const text = filterText(f, label(f.column));
              return <button type="button" key={`${i}-${text}`} className="amz-chip amz-chip-neutral query-chip query-chip-button"
                aria-label={`Edit filter ${text}`} aria-invalid={filterErrors[i] ? true : undefined}
                aria-describedby={filterErrors[i] ? `filter-error-${i}` : undefined} onClick={() => setEditing(i)}>{text}</button>;
            })}
            <Button size="xs" variant="default" onClick={() => setEditing("new")}>Add filter</Button>
          </div>
          {editing !== null && <FilterEditor key={String(editing)} columns={form.columns}
            initial={editing === "new" ? null : spec.filters[editing]}
            onCancel={() => setEditing(null)}
            onApply={(f: Filter) => {
              change({ ...spec, filters: editing === "new" ? [...spec.filters, f] : spec.filters.map((x, i) => (i === editing ? f : x)) });
              setEditing(null);
            }}
            onRemove={editing === "new" ? undefined : () => {
              change({ ...spec, filters: spec.filters.filter((_, i) => i !== editing) });
              setEditing(null);
            }} />}
        </div>

        <div role="group" aria-label="Sort" className="query-group" data-testid="chips-sort">
          <Text fw={600} size="sm">Sort</Text>
          <div className="chip-row">
            {spec.sort.map((s: SortKey) => (
              <span className="amz-chip amz-chip-neutral query-chip" key={s.column}>
                {label(s.column)}, {s.direction === "desc" ? "high to low" : "low to high"}
                <button type="button" className="chip-x" aria-label={`Remove sort ${label(s.column)}`}
                  onClick={() => change({ ...spec, sort: spec.sort.filter((x) => x.column !== s.column) })}>×</button>
              </span>))}
          </div>
          {spec.sort.length < 3 && <div className="query-actions">
            <NativeSelect label="Add sort column" value={sortColumn} onChange={(e) => setSortColumn(e.currentTarget.value)}
              data={[{ value: "", label: "Choose a column..." },
                     ...form.columns.filter((c) => !spec.sort.some((s) => s.column === c.key)).map((c) => ({ value: c.key, label: c.label }))]} />
            <NativeSelect label="Add sort direction" value={sortDirection} onChange={(e) => setSortDirection(e.currentTarget.value as "asc" | "desc")}
              data={[{ value: "asc", label: "low to high" }, { value: "desc", label: "high to low" }]} />
            <Button size="xs" variant="default" disabled={!sortColumn}
              onClick={() => { change({ ...spec, sort: [...spec.sort, { column: sortColumn, direction: sortDirection }] }); setSortColumn(""); }}>
              Add sort</Button>
          </div>}
        </div>

        {(errors.length > 0 || groupError) && <div role="alert" className="query-errors">
          <ul>{errors.map(([i, sentence]) => <li key={i} id={`filter-error-${i}`}>{sentence}</li>)}
            {groupError && <li>{groupError}</li>}</ul>
        </div>}

        <div className="query-actions">
          <Button data-testid="query-show" disabled={busy !== null || spec.columns.length === 0} onClick={() => void show()}>Show result</Button>
          <Button data-testid="query-reset" variant="default" disabled={busy !== null} onClick={() => void reset()}>Start over</Button>
        </div>
        {confirming && <Alert color="var(--amz-info)" role="alert" title="You edited this query">
          <Text size="sm">Start over anyway? Your edits are lost.</Text>
          <div className="query-actions">
            <Button size="xs" onClick={() => void reset()}>Yes, start over</Button>
            <Button size="xs" variant="default" onClick={() => setConfirming(false)}>Keep editing</Button>
          </div>
        </Alert>}
      </section>}
    </div>
  );
}
