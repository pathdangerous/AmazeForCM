import { Alert, Button, Text, Title } from "@mantine/core";
import { useCallback, useEffect, useState } from "react";
import { describeError, dismissSuggestion, getDefectSuggestions, words, type Defect, type Suggestion } from "../api";
import RaiseDefect from "./RaiseDefect";

// Phase 7.25, T4: the defects code suggests (plan docs/plans/phase-7.25.md, assumption 15): a group referred to the provider, a
// recurring pattern, two missed deliveries in a week, a rule that fails loads in a row. No model finds them and nothing is raised
// until a person presses Raise. Dismiss hides one for that source until it happens again (a newer occurrence is a new suggestion).
const KIND: Record<string, string> = {
  provider_referral: "referred to the provider", recurring_pattern: "recurring pattern", delivery: "missed deliveries",
  rule_failure: "fails load after load",
};

export default function SuggestedDefects({ devUser, onRaised }: { devUser: string; onRaised?: (defect: Defect) => void }) {
  const [rows, setRows] = useState<Suggestion[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => getDefectSuggestions(devUser)
    .then((a) => { setRows(a.outcome === "suggestions_found" ? a.suggestions : []); setError(null); })
    .catch((err: unknown) => setError(describeError(err))), [devUser]);
  useEffect(() => { void load(); }, [load]);

  const dismiss = (s: Suggestion) => dismissSuggestion(s, devUser).then(() => load())
    .catch((err: unknown) => setError(describeError(err)));

  return (
    <section aria-label="Suggested defects" data-testid="suggested-defects">
      <Title order={3} mt="md" mb="xs">Suggested</Title>
      <Text size="sm" className="muted" mb="xs">
        Found by code from the data, not by a model. Nothing is raised until you press Raise; Dismiss hides one until it happens again.
      </Text>
      {error && <Alert role="alert" color="red" mb="xs">{error}</Alert>}
      {rows !== null && rows.length === 0 && !error && <Text className="muted" data-testid="suggested-none">Nothing is suggested now.</Text>}
      <ul style={{ listStyle: "none", padding: 0, margin: 0 }}>
        {(rows ?? []).map((s) => (
          <li key={`${s.source_kind}|${s.source_ref}|${s.marker}`} data-testid={`suggestion-${s.source_kind}`}
              style={{ border: "1px solid var(--amz-line)", borderRadius: 6, padding: "8px 12px", margin: "6px 0" }}>
            <Text fw={600}>{s.title}</Text>
            <Text size="sm">
              <span className="amz-chip amz-chip-neutral">{KIND[s.source_kind] ?? words(s.source_kind)}</span>{" "}
              <a href={`#/feed/${s.feed_id}`}>{s.feed_code}</a>{s.rule_key ? <> · <code>{s.rule_key}</code></> : null}
            </Text>
            <Text size="sm">{s.reason}</Text>
            <div style={{ display: "flex", gap: 8, marginTop: 6, flexWrap: "wrap", alignItems: "flex-start" }}>
              <RaiseDefect devUser={devUser} label="Raise defect"
                           source={{ kind: s.source_kind, ref: s.source_ref, title: s.title, description: s.reason }}
                           onRaised={(d) => { void load(); onRaised?.(d); }} />
              <Button size="xs" variant="default" aria-label={`Dismiss: ${s.title}`} onClick={() => void dismiss(s)}>Dismiss</Button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
