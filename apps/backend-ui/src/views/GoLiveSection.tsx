import { Button, Group, NativeSelect, Text, TextInput } from "@mantine/core";
import { useState, type ReactNode } from "react";
import { apiPost, describeError, type FeedPage } from "../api";
import { formatWhen } from "../theme";
import FeedSection, { useReportAttention, waitsForUser } from "./FeedSection";
import ImpactPanel from "./ImpactPanel";
import PipelinePanel from "./PipelinePanel";

// Step 11 on a registered feed (phase 6 plan, section 10). Prepare (backend team): a test load of the latest file,
// then the ReviewSummariserAgent's draft. The draft is the agent's: it decides nothing. The feed's named owner, and
// only that person, approves it (the daily job then loads the feed; hypercare starts) or rejects it with a note and
// the step the feed goes back to.

const STEPS = [
  { value: "05", label: "05 Glossary" },
  { value: "06", label: "06 Mapping" },
  { value: "09", label: "09 Rules" },
] as const;

export default function GoLiveSection({ page, devUser, userId, roles, people, fourEyes = true, onChange, onMessage, onError, notice, onAttention }: {
  page: FeedPage; devUser: string; userId: string; roles: string[]; people: Record<string, string>; fourEyes?: boolean;
  onChange: () => void; onMessage: (m: string) => void; onError: (m: string | null) => void;
  notice?: ReactNode; // phase 7.5: the page's result line, when it is ours
  onAttention?: (needed: boolean) => void; // phase 7.28: a prepared go-live waits for this user's approval
}) {
  const name = (id: string) => people[id] ?? id; // phase 7.5, assumption 12
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [step, setStep] = useState<"05" | "06" | "09" | "">("");
  const [held, setHeld] = useState<string | null>(null);
  const [impactBlocked, setImpactBlocked] = useState(false); // phase 7.23: a breaking impact is not ticked yet
  const { feed, go_live: live } = page;
  const summary = live.pending_summary;
  const owner = page.registration?.owner_id ?? null;
  const canPrepare = roles.includes("backend_team");
  const isOwner = roles.includes("data_owner") && owner === userId;
  useReportAttention(onAttention, !!summary && isOwner && waitsForUser(summary, roles, userId, fourEyes));

  async function run(work: () => Promise<string>) {
    setBusy(true);
    try {
      const message = await work();
      onError(null);
      onMessage(message);
      onChange();
    } catch (err: unknown) {
      onError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  const prepare = () => run(async () => {
    setHeld(null);
    const r = await apiPost<{ result: { outcome?: string; stage?: string; reason?: string } }>(
      `/api/amaze/feeds/${feed.id}/go-live/summary`, {}, devUser);
    if (r.result.outcome === "test_failed_held") {
      setHeld(`The test load failed at ${r.result.stage} (${(r.result.reason ?? "").replaceAll("_", " ")}). The feed is held.`);
      return "The test load failed: nothing was proposed.";
    }
    return "Go-live summary ready for the owner.";
  });
  const approve = () => run(async () => {
    const r = await apiPost<{ result: { hypercare_until: string; daily_run_utc: string } }>(
      `/api/amaze/proposals/${summary!.id}/decision`, { decision: "approved" }, devUser);
    return `Approved: the daily job loads this feed at ${r.result.daily_run_utc} UTC; hypercare until ${formatWhen(r.result.hypercare_until)}.`;
  });
  const reject = () => run(async () => {
    await apiPost(`/api/amaze/proposals/${summary!.id}/decision`, { decision: "rejected", note, back_to_step: step }, devUser);
    setNote("");
    setStep("");
    return `Rejected: the feed goes back to step ${step}.`;
  });

  return (
    <FeedSection name="go-live" title="Go-live">
      {notice}
      {live.latest ? (
        <Text data-testid="go-live-latest">
          Version {live.latest.version} approved by {name(live.latest.approved_by)}; the daily job loads this feed.{" "}
          <span className={live.hypercare_active ? "ok" : "muted"}>
            Hypercare {live.hypercare_active ? "until" : "ended"} {formatWhen(live.latest.hypercare_until)}.
          </span>
        </Text>
      ) : <Text className="muted" data-testid="go-live-none">Not live: the owner has not approved it for loading.</Text>}
      {held && <Text className="bad" role="alert" data-testid="go-live-held">{held}</Text>}

      {summary && (
        <div className="detail" data-testid="go-live-summary">
          <div className="muted">ReviewSummariserAgent's draft; it decides nothing. The owner is {owner ? name(owner) : "not named"}.</div>
          <p>{summary.payload.summary}</p>
          {summary.payload.highlights.length > 0 && <ul>{summary.payload.highlights.map((h) => <li key={h}>{h}</li>)}</ul>}
          {summary.payload.risks.length > 0 && (
            <ul data-testid="go-live-risks">{summary.payload.risks.map((r) => <li key={r} className="bad">{r}</li>)}</ul>
          )}
          <p data-testid="go-live-unmapped">
            Not loaded (unmapped columns): {summary.payload.unmapped_columns.length > 0
              ? summary.payload.unmapped_columns.map((c) => <code key={c}>{c} </code>) : "none"}
          </p>
          <p data-testid="go-live-rejected-glossary">
            Rejected glossary proposals: {summary.payload.rejected_glossary.length > 0
              ? summary.payload.rejected_glossary.map((g) => <span key={g.source_field}><code>{g.source_field}</code>
                {g.note ? ` (${g.note})` : ""} </span>) : "none"}
          </p>
          <Text size="sm">The owner can approve only code that has a passed pipeline run; the backend team runs it.</Text>
          <PipelinePanel feedId={feed.id} devUser={devUser} canRun={roles.includes("backend_team")} />
          {live.latest && ( // the first go-live has no consumers yet; from version 2 a product may depend on the old code
            <ImpactPanel feedId={feed.id} changes={[{ kind: "new_code_version" }]} devUser={devUser} onGate={setImpactBlocked} />
          )}
          {isOwner ? (
            <Group gap="xs">
              <Button size="xs" disabled={busy || (!!live.latest && impactBlocked)} data-testid="approve-go-live"
                      onClick={approve}>Approve go-live</Button>
              <NativeSelect size="xs" aria-label="Back to step" value={step} data-testid="back-to-step"
                            onChange={(e) => setStep(e.currentTarget.value as typeof step)}
                            data={[{ value: "", label: "— back to step —" }, ...STEPS]} />
              <TextInput size="xs" w={200} aria-label="Note for the rejection" placeholder="Note (needed to reject)"
                         value={note} maxLength={500} onChange={(e) => setNote(e.currentTarget.value)} />
              <Button size="xs" variant="default" disabled={busy || !note.trim() || !step} data-testid="reject-go-live"
                      onClick={reject}>Reject</Button>
            </Group>
          ) : (
            <Text className="muted">Only {owner ? name(owner) : "the named owner"} decides this go-live.</Text>
          )}
        </div>
      )}

      {canPrepare ? (
        <Group gap="sm" mt="sm">
          <Button disabled={busy || !!summary} data-testid="prepare-go-live" onClick={prepare}>
            Prepare go-live
          </Button>
          {summary ? <span className="muted" data-testid="prepare-why">A summary already waits for the owner.</span>
            : <span className="muted">a test load of the latest file, then the agent's summary for the owner</span>}
        </Group>
      ) : <Text className="muted" mt="sm">Only the backend team prepares a go-live.</Text>}
    </FeedSection>
  );
}
