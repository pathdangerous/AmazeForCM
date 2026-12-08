import { Alert, Button, Checkbox, Group, NativeSelect, Text, Textarea, TextInput } from "@mantine/core";
import { useEffect, useRef, useState } from "react";
import {
  abandonRuleSpec, buildRuleSpec, compileRuleSpec, describeError, getPreviewRows, previewRuleSpec, type ManualItemBody,
  type RuleCompileAnswer, type RuleCondition, type RuleRowsShown, type RuleSpec, type RuleSpecBuilt, type RuleSpecRefusal,
  type Workspace,
} from "../../api";
import { Distribution, Rows } from "../RuleRowsPanel";

// Phase 7.38: Add rule -> Describe it. The person describes the rule in words; the RuleBuilderAgent proposes a spec (never
// SQL), shown as chips; code compiles the chips into the rule's SQL (the Query panel, read only, recompiled on every edit with
// no model call); Preview affected rows runs that SQL on the feed's latest file and lists every flagged row. Add item is
// enabled only once the current chips were previewed, so what is added is exactly what was previewed (the API checks it too).

const PAGE = 25;
const SNAKE = /^[a-z][a-z0-9_]*$/;
export const NULL_POLICY = 'An empty value passes every condition except "must be present" and "must be empty".';
const OP_WORDS: Record<string, string> = {
  "=": "is", "!=": "is not", "<": "is less than", "<=": "is at most", ">": "is more than", ">=": "is at least",
  between: "is between", in: "is one of", contains: "contains", starts_with: "starts with", is_null: "must be empty",
  not_null: "must be present", multiple_of: "is a multiple of",
};
const KINDS = [{ value: "value", label: "A check on one column" }, { value: "compare", label: "Compare two columns" },
               { value: "one_row_per", label: "One row per" }, { value: "exists_in", label: "Exists in another feed" }];
const EMPTY: Omit<RuleCondition, "kind"> = { column: null, op: null, value: null, value2: null, values: [], other_column: null,
                                              columns: [], feed_code: null, element_key: null };

function blank(kind: RuleCondition["kind"], first: string | null): RuleCondition {
  if (kind === "one_row_per") return { ...EMPTY, kind, columns: first ? [first] : [] };
  if (kind === "compare") return { ...EMPTY, kind, column: first, op: "=" };
  if (kind === "exists_in") return { ...EMPTY, kind, column: first };
  return { ...EMPTY, kind, column: first, op: "not_null" };
}

// The fields an operator uses; the others are cleared (the compiler refuses a field the operator does not use).
function withOp(c: RuleCondition, op: string): RuleCondition {
  if (op === "is_null" || op === "not_null") return { ...c, op, value: null, value2: null, values: [] };
  if (op === "in") return { ...c, op, value: null, value2: null };
  if (op === "between") return { ...c, op, values: [] };
  return { ...c, op, value2: null, values: [] };
}

function refusalText(answer: RuleSpecRefusal): string {
  if (answer.reason) return answer.reason;
  if (answer.outcome === "unknown_column") return `${answer.column} is not a column of this feed.`;
  if (answer.outcome === "bad_operator_for_type") return `"${OP_WORDS[answer.op ?? ""] ?? answer.op}" does not fit a ${answer.data_type} column.`;
  if (answer.outcome === "type_mismatch") return `${answer.column} and ${answer.other_column} are not of one type.`;
  if (answer.outcome === "reference_not_allowed") return `${answer.element_key} of ${answer.feed_code} is not data this feed may read.`;
  return answer.outcome.replaceAll("_", " ");
}

function Chip({ index, c, built, onChange, onRemove }: {
  index: number; c: RuleCondition; built: RuleSpecBuilt; onChange: (c: RuleCondition) => void; onRemove: () => void;
}) {
  const typeOf = (key: string | null) => built.columns.find((x) => x.key === key)?.data_type ?? "string";
  const type = typeOf(c.column);
  const [listed, setListed] = useState(c.values.join(", ")); // "in": kept as typed, so a comma can be typed
  useEffect(() => { // the chip's values changed from outside (a chip removed above it, a new build): show them
    const typed = listed.split(",").map((v) => v.trim()).filter((v) => v !== "");
    if (typed.join("\n") !== c.values.join("\n")) setListed(c.values.join(", "));
  }, [c.values]); // eslint-disable-line react-hooks/exhaustive-deps
  const columns = built.columns.map((x) => ({ value: x.key, label: x.key }));
  const ops = (c.kind === "compare" ? built.comparisons[type] : built.operators[type]) ?? [];
  const setColumn = (key: string) => {
    const next = { ...c, column: key };
    const allowed = (c.kind === "compare" ? built.comparisons[typeOf(key)] : built.operators[typeOf(key)]) ?? [];
    if (c.kind === "compare" && typeOf(c.other_column) !== typeOf(key)) next.other_column = null;
    onChange(c.kind === "exists_in" || allowed.includes(c.op ?? "") ? next : withOp(next, c.kind === "compare" ? "=" : "not_null"));
  };
  const text = (v: string) => (v.trim() === "" ? null : v);
  return (
    <div role="group" aria-label={`Condition ${index + 1}`}
         style={{ border: "1px solid var(--amz-line)", borderRadius: 16, padding: "6px 10px", margin: "6px 0" }}>
      <Group gap="xs" align="flex-end" wrap="wrap">
        <NativeSelect size="xs" label="Kind" value={c.kind} data={KINDS}
                      onChange={(e) => onChange(blank(e.currentTarget.value as RuleCondition["kind"], c.column ?? c.columns[0] ?? null))} />
        {c.kind !== "one_row_per" && (
          <NativeSelect size="xs" label="Column" value={c.column ?? ""} onChange={(e) => setColumn(e.currentTarget.value)}
                        data={[{ value: "", label: "Choose" }, ...columns]} />
        )}
        {(c.kind === "value" || c.kind === "compare") && (
          <NativeSelect size="xs" label="Check" value={c.op ?? ""} onChange={(e) => onChange(withOp(c, e.currentTarget.value))}
                        data={ops.map((op) => ({ value: op, label: OP_WORDS[op] ?? op }))} />
        )}
        {c.kind === "value" && c.op === "between" && (
          <>
            <TextInput size="xs" label="From" value={c.value ?? ""} onChange={(e) => onChange({ ...c, value: text(e.currentTarget.value) })} />
            <TextInput size="xs" label="To" value={c.value2 ?? ""} onChange={(e) => onChange({ ...c, value2: text(e.currentTarget.value) })} />
          </>
        )}
        {c.kind === "value" && c.op === "in" && (
          <TextInput size="xs" label="Values" description="Separated by commas" value={listed}
                     onChange={(e) => {
                       setListed(e.currentTarget.value);
                       onChange({ ...c, values: e.currentTarget.value.split(",").map((v) => v.trim()).filter((v) => v !== "") });
                     }} />
        )}
        {c.kind === "value" && c.op !== null && !["between", "in", "is_null", "not_null"].includes(c.op) && (
          <TextInput size="xs" label="Value" value={c.value ?? ""} onChange={(e) => onChange({ ...c, value: text(e.currentTarget.value) })} />
        )}
        {c.kind === "compare" && (
          <NativeSelect size="xs" label="Other column" value={c.other_column ?? ""}
                        onChange={(e) => onChange({ ...c, other_column: e.currentTarget.value || null })}
                        data={[{ value: "", label: "Choose" },
                               ...built.columns.filter((x) => x.key !== c.column && x.data_type === type)
                                 .map((x) => ({ value: x.key, label: x.key }))]} />
        )}
        {c.kind === "exists_in" && (
          <NativeSelect size="xs" label="Exists in" value={c.feed_code ? `${c.feed_code}.${c.element_key}` : ""}
                        onChange={(e) => {
                          const [feed, element] = e.currentTarget.value.split(".");
                          onChange({ ...c, feed_code: feed || null, element_key: element || null });
                        }}
                        data={[{ value: "", label: built.references.length ? "Choose" : "No other feed's data on offer" },
                               ...built.references.map((r) => ({ value: `${r.feed_code}.${r.element_key}`,
                                                                 label: `${r.element_key} of ${r.feed_code}` }))]} />
        )}
        <Button size="compact-xs" variant="subtle" onClick={onRemove}>Remove condition</Button>
      </Group>
      {c.kind === "one_row_per" && (
        <div role="group" aria-label="Columns that appear once together" style={{ marginTop: 4 }}>
          {built.columns.map((x) => (
            <Checkbox key={x.key} size="xs" mt={2} label={x.key} checked={c.columns.includes(x.key)}
                      onChange={(e) => onChange({ ...c, columns: e.currentTarget.checked ? [...c.columns, x.key]
                                                                                       : c.columns.filter((k) => k !== x.key) })} />
          ))}
        </div>
      )}
    </div>
  );
}

function Preview({ shown, devUser, onPage }: { shown: RuleRowsShown; devUser: string; onPage: (page: number) => void }) {
  const [allColumns, setAllColumns] = useState(false);
  const pages = Math.max(1, Math.ceil(shown.counts.shown / shown.size));
  const columns = allColumns ? shown.columns : shown.columns.filter((c) => c.affected);
  return (
    <div data-testid="rule-preview" style={{ marginTop: 8 }}>
      <Text fw={600} data-testid="preview-counts">{`Flags ${shown.counts.failing} of ${shown.counts.rows} rows`}</Text>
      <Text size="xs" c="dimmed">Run on the feed's latest file. Every flagged row is listed, with its row number in the file.</Text>
      {shown.distribution && <Distribution spread={shown.distribution} />}
      <Checkbox size="xs" my={6} label="Show all columns" checked={allColumns} onChange={(e) => setAllColumns(e.currentTarget.checked)} />
      {shown.rows.length === 0 ? <Text>No row is flagged.</Text> : <Rows shown={{ ...shown, columns }} devUser={devUser} />}
      <Group gap="xs" mt={6}>
        <Button size="xs" variant="default" disabled={shown.page <= 1} onClick={() => onPage(shown.page - 1)}>Previous page</Button>
        <Text size="sm">{`Page ${shown.page} of ${pages}`}</Text>
        <Button size="xs" variant="default" disabled={shown.page >= pages} onClick={() => onPage(shown.page + 1)}>Next page</Button>
      </Group>
    </div>
  );
}

export default function DescribeRule({ ws, devUser, submit }: {
  ws: Workspace; devUser: string; submit: (body: ManualItemBody) => Promise<boolean>;
}) {
  const id = ws.session.id;
  const [words, setWords] = useState("");
  const [built, setBuilt] = useState<RuleSpecBuilt | null>(null);
  const [spec, setSpec] = useState<RuleSpec | null>(null);
  const [key, setKey] = useState("");
  const [description, setDescription] = useState("");
  const [query, setQuery] = useState<RuleCompileAnswer | null>(null);
  const [preview, setPreview] = useState<{ id: string; spec: string; shown: RuleRowsShown } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [working, setWorking] = useState(false);
  const pending = useRef<string | null>(null); // the agent's spec, rejected (abandoned) if the form is left without adding it
  const compiles = useRef(0); // only the newest compile answer is shown

  useEffect(() => () => {
    if (pending.current) void abandonRuleSpec(id, pending.current, devUser).catch(() => undefined);
  }, [id, devUser]);

  async function run(work: () => Promise<void>) {
    setWorking(true);
    setError(null);
    try {
      await work();
    } catch (err: unknown) {
      setError(describeError(err));
    } finally {
      setWorking(false);
    }
  }

  const build = () => run(async () => {
    if (pending.current) { // Build rule again: the earlier spec is abandoned first
      const old = pending.current;
      pending.current = null;
      await abandonRuleSpec(id, old, devUser).catch(() => undefined);
    }
    const answer = await buildRuleSpec(id, words, devUser);
    pending.current = answer.proposal_id;
    setBuilt(answer);
    setSpec(answer.spec);
    setKey(answer.rule_key);
    setDescription(answer.description);
    setQuery(answer.query);
    setPreview(null);
  });

  const edit = (next: RuleSpec) => { // code compiles the chips; no model call
    setSpec(next);
    setPreview(null);
    const mine = ++compiles.current;
    compileRuleSpec(id, next, devUser)
      .then((answer) => { if (mine === compiles.current) setQuery(answer); })
      .catch((err: unknown) => setError(describeError(err)));
  };

  const previewNow = () => run(async () => {
    if (!built || !spec) return;
    const answer = await previewRuleSpec(id, built.proposal_id, spec, PAGE, devUser);
    if (answer.outcome === "rule_previewed") {
      const ran = answer as Extract<typeof answer, { outcome: "rule_previewed" }>;
      setPreview({ id: ran.preview_id, spec: JSON.stringify(spec), shown: ran.rows });
    } else {
      setError(`The preview did not run: ${refusalText(answer as RuleSpecRefusal)}`);
    }
  });

  const page = (n: number) => run(async () => {
    if (!preview) return;
    const answer = await getPreviewRows(id, preview.id, n, PAGE, devUser);
    if (answer.outcome === "rows_shown") setPreview({ ...preview, shown: answer });
    else setError(`The rows could not be read: ${"reason" in answer ? answer.reason : answer.outcome}`);
  });

  const add = async () => {
    if (!built || !spec) return;
    const proposal = pending.current;
    pending.current = null; // added: not abandoned when the form closes
    if (!(await submit({ kind: "rule", spec, built_from: built.proposal_id, rule_key: key, description: description.trim() }))) {
      pending.current = proposal; // refused (a back-test, a newer file): still the person's to add or abandon
    }
  };

  const compiled = query?.outcome === "rule_compiled" ? (query as { sql: string }).sql : null;
  const previewed = preview !== null && spec !== null && preview.spec === JSON.stringify(spec);
  const canAdd = previewed && compiled !== null && SNAKE.test(key) && description.trim() !== "" && !working;
  const first = built?.columns[0]?.key ?? null;

  return (
    <div data-testid="describe-rule">
      <Textarea label="Describe the rule" rows={2} maxLength={500} value={words}
                placeholder="For example: lot size is a multiple of 100"
                onChange={(e) => setWords(e.currentTarget.value)} />
      <Text size="xs" c="dimmed" mt={4}>{NULL_POLICY}</Text>
      <Button size="xs" mt="xs" disabled={working || words.trim() === ""} onClick={() => void build()}>Build rule</Button>
      {error && <Alert role="alert" color="red" mt="xs">{error}</Alert>}
      {built && spec && (
        <>
          {built.notes.length > 0 && (
            <ul aria-label="Notes from the agent" style={{ margin: "8px 0", paddingLeft: 18 }}>
              {built.notes.map((n) => <li key={n}><Text size="sm">{n}</Text></li>)}
            </ul>
          )}
          <Text fw={600} mt="sm">A good row:</Text>
          {spec.conditions.length > 1 && (
            <NativeSelect size="xs" w={260} label="A good row meets" value={spec.combine}
                          onChange={(e) => edit({ ...spec, combine: e.currentTarget.value as RuleSpec["combine"] })}
                          data={[{ value: "all", label: "every condition" }, { value: "any", label: "at least one condition" }]} />
          )}
          {spec.conditions.map((c, i) => (
            <Chip key={`${built.proposal_id}-${i}-${c.kind}`} index={i} c={c} built={built}
                  onChange={(next) => edit({ ...spec, conditions: spec.conditions.map((x, j) => (j === i ? next : x)) })}
                  onRemove={() => edit({ ...spec, conditions: spec.conditions.filter((_, j) => j !== i) })} />
          ))}
          <Button size="compact-xs" variant="default" onClick={() => edit({ ...spec, conditions: [...spec.conditions, blank("value", first)] })}>
            Add condition
          </Button>
          <TextInput label="Rule key" mt="xs" value={key} error={SNAKE.test(key) ? undefined : "Use lower-case letters, digits and underscores, starting with a letter."}
                     onChange={(e) => setKey(e.currentTarget.value)} />
          <TextInput label="Description" value={description} onChange={(e) => setDescription(e.currentTarget.value)} />
          <section aria-label="Query" style={{ marginTop: 10 }}>
            <Group gap="xs" justify="space-between">
              <Text fw={600}>Query</Text>
              <Button size="compact-xs" variant="default" disabled={compiled === null}
                      onClick={() => { try { void navigator.clipboard?.writeText(compiled ?? ""); } catch { /* no clipboard: select the text */ } }}>
                Copy
              </Button>
            </Group>
            {compiled !== null ? (
              <pre data-testid="rule-query" style={{ fontFamily: "monospace", background: "var(--amz-subtle)", color: "var(--amz-text)",
                                                     padding: 8, borderRadius: 4, overflowX: "auto", whiteSpace: "pre-wrap", margin: "4px 0" }}>
                {compiled}
              </pre>
            ) : (
              <Text role="status" size="sm" data-testid="rule-query-refused">
                {query ? `No query yet: ${refusalText(query as RuleSpecRefusal)}` : "No query yet."}
              </Text>
            )}
            <Text size="xs" c="dimmed">Written by code from the conditions above, exactly as it will be stored and run.</Text>
          </section>
          <Button size="xs" mt="xs" variant="default" disabled={working || compiled === null} onClick={() => void previewNow()}>
            Preview affected rows
          </Button>
          {preview && previewed && <Preview shown={preview.shown} devUser={devUser} onPage={(n) => void page(n)} />}
          <div>
            <Button size="xs" mt="xs" disabled={!canAdd} onClick={() => void add()}>Add item</Button>
            {!previewed && <Text size="xs" c="dimmed">Preview the affected rows first: Add item stores exactly what was previewed.</Text>}
          </div>
        </>
      )}
    </div>
  );
}
