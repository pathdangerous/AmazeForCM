import { Text } from "@mantine/core";
import { useEffect, useRef, useState } from "react";
import { describeError, getImpact, type ImpactChange, type ImpactResult, type Severity } from "../api";

// Phase 7.23, T3: what depends on the thing a person is about to approve, shown above the approve button. The API computes it
// from the tables (no model). A breaking impact asks for the tick "I have seen the impact"; the panel tells its host through
// onGate(true) to keep the button disabled until it is ticked. The gate is the browser's only: the approval rules do not change.
// While the impact is being read the gate is closed, so the tick cannot be skipped by a quick click; if it cannot be read, the
// panel says so and opens the gate (an approval is never held by a screen that failed).
const FILL: Record<Severity, { background: string; color: string }> = {
  breaking: { background: "var(--amz-fail)", color: "var(--amz-on-fail)" },
  changed: { background: "var(--amz-dlv-held)", color: "var(--amz-dlv-held-text)" },
  informational: { background: "var(--amz-info)", color: "var(--amz-on-bright)" },
};
const WORD: Record<Severity, string> = { breaking: "Breaking", changed: "Changed", informational: "Informational" };

export function SeverityChip({ severity }: { severity: Severity }) {
  return <span data-testid="impact-severity" data-severity={severity}
               style={{ ...FILL[severity], borderRadius: 4, padding: "1px 8px", fontSize: 13, fontWeight: 600 }}>{WORD[severity]}</span>;
}

export default function ImpactPanel({ feedId, changes, devUser, onGate }: {
  feedId: string | null; changes: ImpactChange[]; devUser: string; onGate: (blocked: boolean) => void;
}) {
  const [result, setResult] = useState<ImpactResult | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [seen, setSeen] = useState(false);
  const key = JSON.stringify([feedId, changes]);

  useEffect(() => {
    let current = true;
    setResult(null);
    setFailed(null);
    setSeen(false);
    getImpact(feedId, changes, devUser)
      .then((r) => current && setResult(r))
      .catch((err: unknown) => current && setFailed(describeError(err)));
    return () => { current = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `key` stands for feedId and changes
  }, [key, devUser]);

  const breaking = result?.outcome === "impact_found" && result.severity === "breaking";
  const loading = result === null && failed === null;
  const gate = useRef(onGate); // the host may pass a new function at every render; only the state is a reason to tell it
  gate.current = onGate;
  useEffect(() => { gate.current(loading || (breaking && !seen)); }, [loading, breaking, seen]);

  if (failed) return <Text size="sm" className="muted" role="status" data-testid="impact-failed">The impact could not be read: {failed}</Text>;
  if (result === null) return <Text size="sm" className="muted" role="status" data-testid="impact-loading">Checking what depends on this…</Text>;
  if (result.outcome !== "impact_found") {
    return <Text size="sm" className="muted" data-testid="impact-none">
      {result.outcome === "no_impact" ? `No impact: ${result.reason}` : `Impact not checked: ${result.detail}`}
    </Text>;
  }
  return (
    <section data-testid="impact-panel" data-severity={result.severity} aria-label="Impact of this change"
             style={{ border: "1px solid var(--amz-line)", borderRadius: 6, padding: "8px 12px", margin: "8px 0", maxWidth: 720 }}>
      <Text fw={600} mb={4}>Impact <SeverityChip severity={result.severity} /></Text>
      {result.items.map((item, i) => (
        <div key={`${item.product_code}-${item.change_kind}-${i}`} data-testid="impact-item" data-severity={item.severity}
             style={{ margin: "6px 0" }}>
          <Text size="sm"><strong>{item.product_name}</strong> <SeverityChip severity={item.severity} /> {item.summary}</Text>
          {item.columns.length > 0 && (
            <ul data-testid="impact-columns" style={{ margin: "2px 0", paddingLeft: 18 }}>
              {item.columns.map((c) => (
                <li key={`${c.element_key}-${c.effect}`}>
                  <strong>{c.source_column ?? c.name}</strong> ({c.name}): {c.effect}
                </li>
              ))}
            </ul>
          )}
          <Text size="sm" data-testid="impact-consumers">
            {item.consumers.count === 0 ? "No consumer has asked for this data yet."
              : `${item.consumers.count} consumer${item.consumers.count === 1 ? "" : "s"}: ${item.consumers.names.join(", ")}.`}
          </Text>
        </div>
      ))}
      {breaking && (
        <label style={{ display: "block", marginTop: 4 }}>
          <input type="checkbox" data-testid="impact-seen" checked={seen} onChange={(e) => setSeen(e.currentTarget.checked)} />
          {" "}I have seen the impact
        </label>
      )}
    </section>
  );
}
