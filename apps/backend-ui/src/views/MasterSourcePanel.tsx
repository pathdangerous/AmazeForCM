import { Alert, Button, Text } from "@mantine/core";
import { useEffect, useState } from "react";
import { apiGet, apiPost, describeError, type MasterSourceAnswer, type MasterSourceSavedT, type User } from "../api";

// Phase 7.37a, T2 (plan docs/plans/phase-7.37a.md, A16): a feed marked as the Bloomberg security master source, in the feed
// page's Schedule section and the onboarding's Schedule & SLA step. A person's setting, by the backend team; a released load of
// the source is mastered. Only one feed can be the source: the server refuses a second (409, in words).
// Phase 7.37c: a second provider, Refinitiv; each provider has one source feed, kept as its own copy.
const BBG = { kind: "security_master", provider: "bloomberg" } as const;
const RFT = { kind: "security_master", provider: "refinitiv" } as const;
const NAMES: Record<string, string> = { bloomberg: "Bloomberg", refinitiv: "Refinitiv" };

export default function MasterSourcePanel({ feedId, me, devUser, onSaved }: {
  feedId: string; me: User | null; devUser: string; onSaved?: () => void;
}) {
  const [answer, setAnswer] = useState<MasterSourceAnswer | null>(null);
  const [reads, setReads] = useState(0);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const maySet = !!me && me.roles.includes("backend_team");

  useEffect(() => {
    let live = true;
    apiGet<MasterSourceAnswer>(`/api/amaze/feeds/${feedId}/master-source`, devUser)
      .then((a) => { if (live) setAnswer(a); })
      .catch((err: unknown) => { if (live) setError(describeError(err)); });
    return () => { live = false; };
  }, [feedId, devUser, reads]);

  const current = answer?.current ?? null;
  const isSource = current?.kind === "security_master";

  const save = async (body: typeof BBG | typeof RFT | { kind: null; provider: null }) => {
    setBusy(true);
    setError(null);
    setNote(null);
    try {
      const saved = await apiPost<MasterSourceSavedT>(`/api/amaze/feeds/${feedId}/master-source`, body, devUser);
      setNote(saved.outcome === "master_source_saved" ? `Saved as version ${saved.version.version}.` : "Nothing changed.");
      setReads((n) => n + 1);
      onSaved?.();
    } catch (err: unknown) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div data-testid="master-source-panel" style={{ marginTop: 12 }}>
      <h3 style={{ margin: "8px 0 4px" }}>Master source</h3>
      {answer && (
        <Text size="sm" data-testid="master-source-current">
          {isSource ? `Master source: the ${NAMES[current!.provider ?? ""] ?? current!.provider} security master source (version ${current!.version}).`
                    : "Master source: not a master source."}
        </Text>
      )}
      {answer && (
        <Text size="sm" className="muted">Each released load of the source becomes the security master (Masters).</Text>
      )}
      {note && <Text role="status" data-testid="master-source-note">{note}</Text>}
      {maySet && answer && !isSource && (
        <Button variant="default" size="xs" mt="xs" data-testid="master-source-mark" disabled={busy} onClick={() => save(BBG)}>
          Mark as the Bloomberg security master source
        </Button>
      )}
      {maySet && answer && !isSource && (
        <Button variant="default" size="xs" mt="xs" ml="xs" data-testid="master-source-mark-refinitiv" disabled={busy}
                onClick={() => save(RFT)}>
          Mark as the Refinitiv security master source
        </Button>
      )}
      {maySet && answer && isSource && (
        <Button variant="default" size="xs" mt="xs" data-testid="master-source-clear" disabled={busy}
                onClick={() => save({ kind: null, provider: null })}>
          Stop being the master source
        </Button>
      )}
      {error && <Alert color="red" variant="light" role="alert" data-testid="master-source-error" mt="xs">{error}</Alert>}
    </div>
  );
}
