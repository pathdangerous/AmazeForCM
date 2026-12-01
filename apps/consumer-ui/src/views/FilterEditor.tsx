import { Button, NativeSelect, Text, Textarea, TextInput } from "@mantine/core";
import { useId, useState } from "react";
import type { Filter, FormColumn, Operator } from "../api";

export const OP_LABEL: Record<Operator, string> = {
  "=": "is", "!=": "is not", "<": "is below", "<=": "is at most", ">": "is above", ">=": "is at least", between: "is between",
  in: "is one of", contains: "contains", starts_with: "starts with", is_null: "is missing", not_null: "has a value",
};

// The words of a filter chip: "Coupon > 4", "Sector in Energy, Technology", "Ticker is missing".
export function filterText(f: Filter, label: string): string {
  switch (f.op) {
    case "is_null": return `${label} is missing`;
    case "not_null": return `${label} has a value`;
    case "between": return `${label} between ${f.value} and ${f.value2}`;
    case "in": return `${label} in ${f.values.join(", ")}`;
    case "contains": return `${label} contains ${f.value}`;
    case "starts_with": return `${label} starts with ${f.value}`;
    default: return `${label} ${f.op} ${f.value}`;
  }
}

const inputType = (c: FormColumn) => (c.data_type === "integer" || c.data_type === "decimal" ? "number" : c.data_type === "date" ? "date" : "text");
const NEEDS_NONE: Operator[] = ["is_null", "not_null"];

type Props = {
  columns: FormColumn[];
  initial: Filter | null; // null: a new filter
  onApply: (filter: Filter) => void;
  onCancel: () => void;
  onRemove?: () => void;
};

// One filter, edited in place under its chip: a column, an operator its type allows, and the value(s) that operator takes.
export default function FilterEditor({ columns, initial, onApply, onCancel, onRemove }: Props) {
  const [column, setColumn] = useState(initial?.column ?? columns[0].key);
  const [op, setOp] = useState<Operator>(initial?.op ?? "=");
  const [value, setValue] = useState(initial?.value ?? "");
  const [value2, setValue2] = useState(initial?.value2 ?? "");
  const [list, setList] = useState(initial?.values.join("\n") ?? "");
  const [problem, setProblem] = useState<string | null>(null);
  const listId = useId();
  const current = columns.find((c) => c.key === column) ?? columns[0];
  const isBoolean = current.data_type === "boolean";

  function chooseColumn(key: string) {
    const next = columns.find((c) => c.key === key) ?? columns[0];
    setColumn(key);
    setOp("=");
    setValue(next.data_type === "boolean" ? "true" : "");
    setValue2("");
    setList("");
    setProblem(null);
  }

  function apply() {
    const lines = list.split("\n").map((s) => s.trim()).filter(Boolean);
    const missing = op === "between" ? !value.trim() || !value2.trim() : op === "in" ? lines.length === 0
      : !NEEDS_NONE.includes(op) && !value.trim();
    if (missing) {
      setProblem(`A filter on ${current.label} needs a value.`);
      return;
    }
    onApply({
      column, op,
      value: op === "in" || NEEDS_NONE.includes(op) ? null : value.trim(),
      value2: op === "between" ? value2.trim() : null,
      values: op === "in" ? lines : [],
    });
  }

  const single = !NEEDS_NONE.includes(op) && op !== "between" && op !== "in";
  return (
    <div className="query-editor" data-testid="filter-editor">
      <NativeSelect label="Filter column" value={column} onChange={(e) => chooseColumn(e.currentTarget.value)}
        data={columns.map((c) => ({ value: c.key, label: c.label }))} />
      <NativeSelect label="Filter operator" value={op} onChange={(e) => { setOp(e.currentTarget.value as Operator); setProblem(null); }}
        data={current.operators.map((o) => ({ value: o, label: o }))}
        description={`${OP_LABEL[op]}. A row with no value never matches a comparison; use "is missing".`} />
      {single && (isBoolean
        ? <NativeSelect label="Filter value" value={value || "true"} onChange={(e) => setValue(e.currentTarget.value)}
            data={[{ value: "true", label: "true" }, { value: "false", label: "false" }]} />
        : <>
            <TextInput label="Filter value" type={inputType(current)} step={inputType(current) === "number" ? "any" : undefined}
              value={value} onChange={(e) => setValue(e.currentTarget.value)} list={current.values.length ? listId : undefined}
              placeholder={current.data_type === "datetime" ? "YYYY-MM-DDTHH:MM:SS" : undefined} />
            {current.values.length > 0 && <datalist id={listId}>{current.values.map((v) => <option key={v} value={v} />)}</datalist>}
          </>)}
      {op === "between" && <>
        <TextInput label="From" type={inputType(current)} step={inputType(current) === "number" ? "any" : undefined} value={value}
          onChange={(e) => setValue(e.currentTarget.value)} />
        <TextInput label="To" type={inputType(current)} step={inputType(current) === "number" ? "any" : undefined} value={value2}
          onChange={(e) => setValue2(e.currentTarget.value)} />
      </>}
      {op === "in" && <Textarea label="Filter values (one per line)" value={list} onChange={(e) => setList(e.currentTarget.value)} rows={3} />}
      {problem && <Text role="alert" size="sm" className="bad">{problem}</Text>}
      <div className="query-actions">
        <Button size="xs" onClick={apply}>Apply filter</Button>
        <Button size="xs" variant="default" onClick={onCancel}>Cancel</Button>
        {onRemove && <Button size="xs" variant="default" onClick={onRemove}>Remove filter</Button>}
      </div>
    </div>
  );
}
