import { Table, Text, Title } from "@mantine/core";
import { useEffect, useState } from "react";
import { describeError, getLineage, type Lineage } from "../api";
import { formatWhen } from "../theme";
import { SeverityChip } from "./ImpactPanel";

// Phase 7.23, T5: the Impact tab of a feed. The lineage (file, feed, mapped columns, product, consumers) is drawn in SVG and
// said again in words; below it, the recent changes that had an impact, who approved each and how many consumers were told.
// Read only: the API computes it from the tables (no model).
type Found = Extract<Lineage, { outcome: "feed_lineage" }>;

const ROW = 34;
const TOP = 30;
const X = { file: 8, feed: 196, column: 384, product: 640, consumer: 800 };
const W = { file: 168, feed: 168, column: 232, product: 140, consumer: 152 };
const shorten = (text: string, n: number) => (text.length > n ? `${text.slice(0, n - 1)}…` : text);
const base = (ref: string | null) => (ref ? ref.split("/").pop() ?? ref : "no file yet");

function Box({ x, y, w, label, title, note, dashed = false, strong = false, testId, extra }: {
  x: number; y: number; w: number; label: string; title?: string; note?: string; dashed?: boolean; strong?: boolean; testId?: string;
  extra?: Record<string, string>;
}) {
  return (
    <g data-testid={testId} {...extra}>
      <title>{title ?? label}</title>
      <rect x={x} y={y} width={w} height={ROW - 8} rx={4} fill={dashed ? "var(--amz-subtle)" : "var(--amz-panel)"}
            stroke="var(--amz-text)" strokeWidth={strong ? 2 : 1} strokeDasharray={dashed ? "4 3" : undefined} />
      <text x={x + 8} y={y + 17} fontSize={12} fill="var(--amz-text)">{shorten(label, Math.floor((w - (note ? 84 : 0)) / 6.6))}</text>
      {note && <text x={x + w - 6} y={y + 17} fontSize={10} textAnchor="end" fill="var(--amz-text)">{note}</text>}
    </g>
  );
}

function Edge({ x1, y1, x2, y2, dashed = false }: { x1: number; y1: number; x2: number; y2: number; dashed?: boolean }) {
  return <path d={`M${x1},${y1} C${(x1 + x2) / 2},${y1} ${(x1 + x2) / 2},${y2} ${x2},${y2}`} fill="none"
               stroke="var(--amz-text)" strokeWidth={1} strokeDasharray={dashed ? "4 3" : undefined} />;
}

function Diagram({ data }: { data: Found }) {
  const rows = Math.max(data.columns.length, data.consumers.length, 1);
  const height = TOP + rows * ROW + 8;
  const mid = TOP + ((rows * ROW) / 2) - 12;
  const at = (i: number) => TOP + i * ROW;
  const heading = (x: number, text: string) => <text x={x} y={16} fontSize={12} fontWeight={700} fill="var(--amz-text)">{text}</text>;
  return (
    <svg data-testid="lineage-svg" role="img" width="100%" viewBox={`0 0 ${X.consumer + W.consumer + 8} ${height}`}
         aria-label={`Lineage of ${data.feed.code}: the file, the feed, ${data.columns.length} mapped columns, `
           + `${data.product ? `the product ${data.product.name}` : "no product yet"} and ${data.consumers.length} consumers`}
         style={{ maxWidth: 980, display: "block" }}>
      {heading(X.file, "File")}{heading(X.feed, "Feed")}{heading(X.column, "Mapped columns")}
      {heading(X.product, "Product")}{heading(X.consumer, "Consumers")}
      <Edge x1={X.file + W.file} y1={mid + 13} x2={X.feed} y2={mid + 13} />
      {data.columns.map((c, i) => <Edge key={`f${c.source_column}`} x1={X.feed + W.feed} y1={mid + 13} x2={X.column} y2={at(i) + 13} />)}
      {data.product && data.columns.map((c, i) => (
        <Edge key={`p${c.source_column}`} x1={X.column + W.column} y1={at(i) + 13} x2={X.product} y2={mid + 13} dashed={!c.in_product} />))}
      {data.product && data.consumers.map((c, i) => <Edge key={`c${c.user_id}`} x1={X.product + W.product} y1={mid + 13} x2={X.consumer} y2={at(i) + 13} />)}
      <Box x={X.file} y={mid} w={W.file} label={base(data.file.source_ref)} title={data.file.source_ref ?? "no file yet"} />
      <Box x={X.feed} y={mid} w={W.feed} label={data.feed.code} title={`${data.feed.code}: ${data.feed.name}`} strong />
      {data.columns.map((c, i) => (
        <Box key={c.source_column} x={X.column} y={at(i)} w={W.column} dashed={!c.in_product}
             label={`${c.source_column} → ${c.element_name}`} note={c.in_product ? undefined : "not in product"}
             title={`${c.source_column} → ${c.element_name} (${c.element_key})${c.in_product ? "" : ": not in the product yet"}`}
             testId={`lineage-column-${c.source_column}`} extra={{ "data-in-product": String(c.in_product) }} />))}
      {data.product && <Box x={X.product} y={mid} w={W.product} label={data.product.name} title={`${data.product.name} (${data.product.code})`} strong />}
      {data.product && data.consumers.map((c, i) => (
        <Box key={c.user_id} x={X.consumer} y={at(i)} w={W.consumer} label={c.name} title={`${c.name}: ${c.reasons.join("; ")}`} />))}
    </svg>
  );
}

function Words({ data }: { data: Found }) {
  const product = data.product;
  return (
    <ul data-testid="lineage-words" style={{ margin: "8px 0", paddingLeft: 18 }}>
      <li>File: {data.file.source_ref ?? "none yet"}{data.file.last_received_at ? `, last received ${formatWhen(data.file.last_received_at)}` : ""}.</li>
      <li>Feed: <code>{data.feed.code}</code> {data.feed.name}.</li>
      {data.columns.map((c) => (
        <li key={c.source_column} data-testid={`lineage-word-${c.source_column}`} data-in-product={String(c.in_product)}>
          {c.source_column} → {c.element_name}: {c.in_product && product ? `a column of the product ${product.name}` : "not in the product yet"}
        </li>))}
      <li data-testid={product ? undefined : "lineage-no-product"}>
        {product ? `Consumers of ${product.name}: ${data.consumers.length === 0 ? "none yet"
          : data.consumers.map((c) => `${c.name} (${c.reasons.join("; ")})`).join(", ")}.`
          : "This feed has no product yet, so nobody consumes it."}
      </li>
    </ul>
  );
}

export default function ImpactTab({ feedId, devUser, changed }: { feedId: string; devUser: string; changed: number }) {
  const [data, setData] = useState<Lineage | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let current = true;
    getLineage(feedId, devUser).then((d) => current && (setData(d), setError(null)))
      .catch((err: unknown) => current && setError(describeError(err)));
    return () => { current = false; };
  }, [feedId, devUser, changed]);

  if (error) return <Text className="bad" role="alert">{error}</Text>;
  if (!data) return <Text className="muted" role="status">Reading what depends on this feed…</Text>;
  if (data.outcome !== "feed_lineage") return <Text data-testid="lineage-missing">{data.detail}</Text>;
  return (
    <div data-testid="impact-tab">
      <Title order={3} mt="sm" mb="xs">Lineage</Title>
      <Diagram data={data} />
      <Words data={data} />
      <Title order={3} mt="xl" mb="xs">Recent changes</Title>
      {data.recent_changes.length === 0 ? (
        <Text className="muted" data-testid="no-recent-changes">No change with impact has been approved on this feed yet.</Text>
      ) : (
        <Table data-testid="recent-changes" verticalSpacing={4} aria-label="Recent changes with their impact">
          <Table.Thead><Table.Tr><Table.Th>When</Table.Th><Table.Th>Impact</Table.Th><Table.Th>Change</Table.Th>
            <Table.Th>Approved by</Table.Th><Table.Th>Told</Table.Th></Table.Tr></Table.Thead>
          <Table.Tbody>
            {data.recent_changes.map((c) => (
              <Table.Tr key={`${c.at}-${c.kind}-${c.summary}`} data-testid="recent-change" data-severity={c.severity}>
                <Table.Td>{formatWhen(c.at)}</Table.Td>
                <Table.Td><SeverityChip severity={c.severity} /></Table.Td>
                <Table.Td>{c.summary}</Table.Td>
                <Table.Td>{c.approved_by_name}</Table.Td>
                <Table.Td>{c.told === 0 ? "nobody told" : `${c.told} consumer${c.told === 1 ? "" : "s"} told`}</Table.Td>
              </Table.Tr>))}
          </Table.Tbody>
        </Table>
      )}
    </div>
  );
}
