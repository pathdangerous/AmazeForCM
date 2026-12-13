import { Table, Text } from "@mantine/core";
import { useEffect, useState } from "react";
import { describeError, getFeedRuns, type RunPointT, type RunsShownT } from "../api";
import { formatWhen } from "../theme";
import FeedSection from "./FeedSection";

// Phase 7.40, T2: how long the feed's runs take, over its last 30 scheduled loads (read only, computed by the API): per
// measure the average, the 90th percentile, the slowest run and the latest; then load duration as one line, oldest first.
const min = (m: number) => `${m.toFixed(1)} min`;

function At({ p }: { p: RunPointT }) {
  return <>{min(p.minutes)} <span className="muted">({formatWhen(p.received_at)})</span></>;
}

function Chart({ points }: { points: RunPointT[] }) {
  const W = 480, H = 120, L = 48, R = 8, T = 10, B = 16;
  const top = Math.max(...points.map((p) => p.minutes), 1);
  const x = (i: number) => L + ((W - L - R) * i) / Math.max(points.length - 1, 1);
  const y = (m: number) => H - B - ((H - B - T) * Math.max(m, 0)) / top;
  return (
    <svg data-testid="runs-chart" role="img" viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", maxWidth: 560 }}
         aria-label="Load duration over the runs, oldest first">
      <line x1={L} x2={W - R} y1={H - B} y2={H - B} stroke="var(--amz-line)" strokeWidth="1" />
      <text x={4} y={T + 4} fontSize="10" fill="var(--amz-text)">{min(top)}</text>
      <text x={4} y={H - B} fontSize="10" fill="var(--amz-text)">0 min</text>
      <polyline fill="none" stroke="var(--amz-marker)" strokeWidth="2"
                points={points.map((p, i) => `${x(i)},${y(p.minutes)}`).join(" ")} />
      {points.map((p, i) => (
        <circle key={p.load_id} cx={x(i)} cy={y(p.minutes)} r={3} fill="var(--amz-text)">
          <title>{`${formatWhen(p.received_at)}: ${min(p.minutes)}`}</title>
        </circle>
      ))}
    </svg>
  );
}

export default function RunsSection({ feedId, devUser }: { feedId: string; devUser: string }) {
  const [shown, setShown] = useState<RunsShownT | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    getFeedRuns(feedId, devUser).then((r) => { if (live) setShown(r); })
      .catch((err: unknown) => { if (live) setError(describeError(err)); });
    return () => { live = false; };
  }, [feedId, devUser]);

  return (
    <FeedSection name="runs" title="Runs">
      {error && <Text className="bad" data-testid="runs-error">{error}</Text>}
      {!error && !shown && <Text className="muted">Reading the runs…</Text>}
      {shown && (
        <>
          <Text className="muted" size="sm" data-testid="runs-count">
            Over the last {shown.last} scheduled loads ({shown.runs.length} so far), in minutes.
          </Text>
          <Table data-testid="runs-table" verticalSpacing="xs" mt="xs">
            <Table.Thead>
              <Table.Tr><Table.Th>Measure</Table.Th><Table.Th>Average</Table.Th><Table.Th>90th percentile</Table.Th>
                <Table.Th>Slowest</Table.Th><Table.Th>Latest</Table.Th></Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {shown.measures.map((m) => (
                <Table.Tr key={m.measure} data-testid={`runs-measure-${m.measure}`}>
                  <Table.Td>{m.label}</Table.Td>
                  {m.note || m.average === null || m.p90 === null || !m.slowest || !m.latest
                    ? <Table.Td colSpan={4} className="muted">{m.note}</Table.Td>
                    : <>
                        <Table.Td data-testid={`runs-average-${m.measure}`}>{min(m.average)}</Table.Td>
                        <Table.Td data-testid={`runs-p90-${m.measure}`}>{min(m.p90)}</Table.Td>
                        <Table.Td data-testid={`runs-slowest-${m.measure}`}><At p={m.slowest} /></Table.Td>
                        <Table.Td data-testid={`runs-latest-${m.measure}`}><At p={m.latest} /></Table.Td>
                      </>}
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
          {shown.chart.length >= 2 && (
            <div style={{ marginTop: 8 }}>
              <Text size="sm">Load duration, oldest first</Text>
              <Chart points={shown.chart} />
            </div>
          )}
        </>
      )}
    </FeedSection>
  );
}
