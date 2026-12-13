import { Alert, Button, MultiSelect, Text } from "@mantine/core";
import { useEffect, useState } from "react";
import {
  apiGet, apiPost, describeError, type ChainLinkT, type ChainStateT, type DependenciesAnswer, type DependencyVersionT,
  type SuccessorsSavedT, type User,
} from "../api";
import { formatWhen } from "../theme";

// Phase 7.32a, T4: "Depends on" in the feed page's Schedule section (plan docs/plans/phase-7.32a.md). A person's setting, by the
// backend team: the registered feeds this one waits for before it is loaded. Searchable picker (7.39). Below: the open wait, and the
// feeds that depend on this one. The server refuses a cycle, the feed itself or an unregistered feed (422).
// Phase 7.40, T4: two pickers, Runs after (7.32a's list, saved as before) and Runs before (the feeds that run after this one,
// saved as a new version of each feed added or removed, in one transaction); below them, today's chain.
const STATE_WORD: Record<ChainStateT, string> = { released: "Released", held: "Held", failed: "Failed", running: "Running",
                                                  waiting: "Waiting", not_yet_arrived: "Not yet arrived" };

function ChainRow({ link, direction }: { link: ChainLinkT; direction: "after" | "before" }) {
  return (
    <tr data-testid="deps-chain-row" data-direction={direction} data-state={link.state}>
      <td>{direction === "after" ? "Runs after" : "Runs before"}</td>
      <td><a href={`#/feed/${link.feed_id}`}>{link.code}</a></td>
      <td><span className={link.state === "released" ? undefined : link.state === "running" ? "muted" : "bad"}>
        {STATE_WORD[link.state]}</span>{link.received_at && <span className="muted"> ({formatWhen(link.received_at)})</span>}</td>
    </tr>
  );
}

export default function DependenciesPanel({ feedId, me, devUser, onSaved }: {
  feedId: string; me: User | null; devUser: string; onSaved?: () => void; // 7.31b: the onboarding step reads again
}) {
  const [answer, setAnswer] = useState<DependenciesAnswer | null>(null);
  const [reads, setReads] = useState(0);
  const [draft, setDraft] = useState<string[] | null>(null);
  const [before, setBefore] = useState<string[]>([]);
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

  const saveBefore = async () => {
    setBusy(true);
    setError(null);
    try {
      const saved = await apiPost<SuccessorsSavedT>(`/api/amaze/feeds/${feedId}/load-successors`, { runs_before: before },
                                                    devUser);
      const n = saved.versions.length;
      setNote(`Saved: ${n} ${n === 1 ? "feed" : "feeds"} now runs after this one changed.`);
      setDraft(null);
      setReads((k) => k + 1);
      onSaved?.();
    } catch (err: unknown) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  };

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
      {answer?.chain && (answer.chain.predecessors.length > 0 || answer.chain.successors.length > 0) && (
        <div data-testid="deps-chain" style={{ marginTop: 6 }}>
          <Text size="sm">Today's chain (business date {answer.chain.business_date})</Text>
          <table style={{ fontSize: 13, borderCollapse: "collapse" }}>
            <tbody>
              {answer.chain.predecessors.map((l) => <ChainRow key={`a-${l.feed_id}`} link={l} direction="after" />)}
              {answer.chain.successors.map((l) => <ChainRow key={`b-${l.feed_id}`} link={l} direction="before" />)}
            </tbody>
          </table>
        </div>
      )}
      {note && <Text role="status" data-testid="deps-note">{note}</Text>}
      {maySet && answer && !draft && (
        <Button variant="default" size="xs" data-testid="deps-change"
                onClick={() => {
                  setNote(null); setDraft((current?.depends_on ?? []).map((f) => f.feed_id));
                  setBefore(answer.dependents.map((f) => f.feed_id));
                }}>
          Change dependencies
        </Button>
      )}
      {draft && answer && (
        <fieldset data-testid="deps-form" style={{ marginBottom: 8 }}>
          <legend>Load this feed only after these feeds release data for the same business date</legend>
          {answer.choices.length === 0 && <Text size="sm" className="muted">No other registered feed.</Text>}
          {answer.choices.length > 0 && <>
            <MultiSelect label="Runs after" searchable clearable
              placeholder="Search by code or name" nothingFoundMessage="No matching registered feeds"
              data={answer.choices.map(f => ({ value: f.feed_id, label: `${f.code} (${f.name})` }))}
              value={draft} onChange={setDraft} />
            <Button data-testid="deps-save" disabled={busy} onClick={save} mr="xs" mt="xs">Save dependencies</Button>
            <MultiSelect label="Runs before" description="These feeds load only after this one releases data" searchable
              clearable mt="sm" placeholder="Search by code or name" nothingFoundMessage="No matching registered feeds"
              data={answer.choices.map(f => ({ value: f.feed_id, label: `${f.code} (${f.name})` }))}
              value={before} onChange={setBefore} />
            <Button data-testid="deps-save-before" disabled={busy} onClick={saveBefore} mr="xs" mt="xs">Save Runs before</Button>
          </>}
          <Button variant="default" mt="xs" onClick={() => setDraft(null)}>Cancel</Button>
        </fieldset>
      )}
      {error && <Alert color="red" variant="light" role="alert" data-testid="deps-error" mt="xs">{error}</Alert>}
    </div>
  );
}
