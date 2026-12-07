import { Alert, Button, Text, TextInput } from "@mantine/core";
import { useEffect, useState } from "react";
import { apiGet, apiPost, describeError, type FilePatternAnswer, type FilePatternSavedT, type User } from "../api";

// Phase 7.35: the drop folder's file-name pattern in the feed page's Schedule section (plan docs/plans/phase-7.35.md). A person's
// setting, by the backend team: tokens {yyyy} {MM} {dd}, the rest literal. Below it, the files the pattern ignores (T3): shown
// only, no action. The server refuses a pattern with no date token, a token twice or an unknown token (422, in words).
export default function FilePatternPanel({ feedId, me, devUser, onSaved }: {
  feedId: string; me: User | null; devUser: string; onSaved?: () => void; // 7.31b: the onboarding step reads again
}) {
  const [answer, setAnswer] = useState<FilePatternAnswer | null>(null);
  const [reads, setReads] = useState(0);
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const maySet = !!me && me.roles.includes("backend_team");

  useEffect(() => {
    let live = true;
    apiGet<FilePatternAnswer>(`/api/amaze/feeds/${feedId}/file-pattern`, devUser)
      .then((a) => { if (live) { setAnswer(a); setError(null); } })
      .catch((err: unknown) => { if (live) setError(describeError(err)); });
    return () => { live = false; };
  }, [feedId, devUser, reads]);

  const pattern = answer?.current?.pattern ?? null;

  const save = async () => {
    if (draft === null) return;
    setBusy(true);
    setError(null);
    try {
      const saved = await apiPost<FilePatternSavedT>(`/api/amaze/feeds/${feedId}/file-pattern`,
                                                     { pattern: draft.trim() || null }, devUser);
      setNote(saved.outcome === "file_pattern_saved" ? `Saved as version ${saved.version.version}.`
                                                     : "Nothing changed: this is the pattern already in force.");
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
    <div data-testid="pattern-panel" style={{ marginTop: 12 }}>
      <h3 style={{ margin: "8px 0 4px" }}>File name</h3>
      {answer && (
        <Text size="sm" data-testid="pattern-current">
          File name pattern: {pattern ?? "none (the newest file in the drop folder is taken)"}
        </Text>
      )}
      {answer && answer.not_matching.length > 0 && (
        <Text size="sm" className="muted" data-testid="pattern-not-matching">
          Not matching the pattern: {answer.not_matching.join(", ")}
        </Text>
      )}
      {note && <Text role="status" data-testid="pattern-note">{note}</Text>}
      {maySet && answer && draft === null && (
        <Button variant="default" size="xs" data-testid="pattern-change" onClick={() => { setNote(null); setDraft(pattern ?? ""); }}>
          {pattern ? "Change pattern" : "Set pattern"}
        </Button>
      )}
      {draft !== null && (
        <div data-testid="pattern-form" style={{ marginBottom: 8 }}>
          <TextInput label="File name pattern" description="{yyyy} {MM} {dd} for the date; the rest exactly as the file is named.
                     Leave empty to take the newest file." placeholder="BBG security master {dd}-{MM}-{yyyy}.csv"
                     value={draft} onChange={(ev) => setDraft(ev.currentTarget.value)} data-testid="pattern-input" />
          <Button data-testid="pattern-save" disabled={busy} onClick={save} mr="xs" mt="xs">Save pattern</Button>
          <Button variant="default" mt="xs" onClick={() => setDraft(null)}>Cancel</Button>
        </div>
      )}
      {error && <Alert color="red" variant="light" role="alert" data-testid="pattern-error" mt="xs">{error}</Alert>}
    </div>
  );
}
