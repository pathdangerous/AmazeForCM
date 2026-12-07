import { Alert, Button, Text } from "@mantine/core";
import { useEffect, useState } from "react";
import { apiGet, apiPost, describeError, type DependenciesAnswer, type DependencyVersionT, type User } from "../api";
import { formatWhen } from "../theme";

// Phase 7.32a, T4: "Depends on" in the feed page's Schedule section (plan docs/plans/phase-7.32a.md). A person's setting, by the
// backend team: the registered feeds this one waits for before it is loaded. Native checkboxes. Below: the open wait, and the
// feeds that depend on this one. The server refuses a cycle, the feed itself or an unregistered feed (422).
export default function DependenciesPanel({ feedId, me, devUser, onSaved }: {
  feedId: string; me: User | null; devUser: string; onSaved?: () => void; // 7.31b: the onboarding step reads again
}) {
  const [answer, setAnswer] = useState<DependenciesAnswer | null>(null);
  const [reads, setReads] = useState(0);
  const [draft, setDraft] = useState<string[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const maySet = !!me && me.roles.includes("backend_team");

  useEffect(() => {
    let live = true;
    apiGet<DependenciesAnswer>(`/api/amaze/feeds/${feedId}/load-dependencies`, devUser)
      .then((a) => { if (live) { setAnswer(a); setError(null); } })
      .catch((err: unknown) => { if (live) setError(describeError(err)); });
    return () => { live = false; };
  }, [feedId, devUser, reads]);

  const current = answer?.current ?? null;
  const codes = (current?.depends_on ?? []).map((f) => f.code);

  const save = async () => {
    if (!draft) return;
    setBusy(true);
    setError(null);
    try {
      const saved = await apiPost<{ outcome: "dependencies_saved"; version: DependencyVersionT }>(
        `/api/amaze/feeds/${feedId}/load-dependencies`, { depends_on: draft }, devUser);
      setNote(`Saved as version ${saved.version.version}.`);
      setDraft(null);
      setReads((n) => n + 1);
      onSaved?.();
    } catch (err: unknown) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div data-testid="deps-panel" style={{ marginTop: 12 }}>
      <h3 style={{ margin: "8px 0 4px" }}>Dependencies</h3>
      {answer && (
        <>
          <Text size="sm" data-testid="deps-current">Depends on: {codes.length ? codes.join(", ") : "none"}</Text>
          {answer.open_wait && (
            <Text size="sm" data-testid="deps-wait">
              Waiting for {answer.open_wait.waiting_on.map((f) => f.code).join(", ")} since {formatWhen(answer.open_wait.at)}
            </Text>
          )}
          {answer.dependents.length > 0 && (
            <Text size="sm" data-testid="deps-dependents">
              Feeds that depend on this one: {answer.dependents.map((f) => f.code).join(", ")}
            </Text>
          )}
        </>
      )}
      {note && <Text role="status" data-testid="deps-note">{note}</Text>}
      {maySet && answer && !draft && (
        <Button variant="default" size="xs" data-testid="deps-change"
                onClick={() => { setNote(null); setDraft((current?.depends_on ?? []).map((f) => f.feed_id)); }}>
          Change dependencies
        </Button>
      )}
      {draft && answer && (
        <fieldset data-testid="deps-form" style={{ marginBottom: 8 }}>
          <legend>Load this feed only after these feeds release data for the same business date</legend>
          {answer.choices.length === 0 && <Text size="sm" className="muted">No other registered feed.</Text>}
          {answer.choices.map((f) => (
            <label key={f.feed_id} style={{ display: "block" }}>
              <input type="checkbox" data-testid={`deps-choice-${f.code}`} checked={draft.includes(f.feed_id)}
                     onChange={(ev) => {
                       const on = ev.currentTarget.checked;
                       setDraft((d) => (d ? (on ? [...d, f.feed_id] : d.filter((x) => x !== f.feed_id)) : d));
                     }} /> {f.code} ({f.name})
            </label>
          ))}
          <Button data-testid="deps-save" disabled={busy} onClick={save} mr="xs" mt="xs">Save dependencies</Button>
          <Button variant="default" mt="xs" onClick={() => setDraft(null)}>Cancel</Button>
        </fieldset>
      )}
      {error && <Alert color="red" variant="light" role="alert" data-testid="deps-error" mt="xs">{error}</Alert>}
    </div>
  );
}
