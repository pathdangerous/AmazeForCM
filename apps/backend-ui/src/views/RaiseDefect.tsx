import { Alert, Button, NativeSelect, Text, TextInput, Textarea } from "@mantine/core";
import { useState } from "react";
import {
  DEFECT_SEVERITIES, describeError, draftDefect, raiseDefect, type Defect, type DefectSeverity, type DefectSourceKind,
  type RaiseAnswer,
} from "../api";

// Phase 7.25: "Raise defect" beside a problem (plan docs/plans/phase-7.25.md, assumptions 9 and 10). A person presses Raise: the
// page never raises one by itself. The evidence is built and copied by the server; this form only holds the person's words
// and, if they want one, a severity (otherwise the server defaults it from the 7.23 impact). A source that already has an open
// defect answers `already_open` with its number and a link; a source the tables no longer hold answers with the reason.
export type DefectSource = {
  kind: DefectSourceKind; ref: string | null; title: string; description?: string;
  feed?: string; // a defect of the person's own: the feed the form starts with
};

export default function RaiseDefect({ source, devUser, onRaised, label = "Raise defect" }: {
  source: DefectSource; devUser: string; onRaised?: (defect: Defect) => void; label?: string;
}) {
  const [open, setOpen] = useState(false);
  const [title, setTitle] = useState(source.title);
  const [description, setDescription] = useState(source.description ?? "");
  const [severity, setSeverity] = useState<DefectSeverity | "">("");
  const [feed, setFeed] = useState(source.feed ?? "");
  const [ruleKey, setRuleKey] = useState("");
  const [elementKey, setElementKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [answer, setAnswer] = useState<RaiseAnswer | null>(null);
  const [drafting, setDrafting] = useState(false);
  const [drafted, setDrafted] = useState(false);
  const [draftRefused, setDraftRefused] = useState<string | null>(null);

  const close = () => { setOpen(false); setAnswer(null); setError(null); setDrafted(false); setDraftRefused(null); };
  // The agent only writes the words (assumption 14): its text lands in the two fields for the person to edit, nothing is raised.
  const draft = async () => {
    if (source.ref === null) return;
    setDrafting(true);
    setError(null);
    setDraftRefused(null);
    try {
      const got = await draftDefect(source.kind, source.ref, devUser);
      if (got.outcome === "draft_ready") {
        setTitle(got.title);
        setDescription(got.description);
        setDrafted(true);
      } else {
        setDraftRefused(got.reason);
      }
    } catch (err: unknown) {
      setError(describeError(err));
    } finally {
      setDrafting(false);
    }
  };
  const raise = async () => {
    setBusy(true);
    setError(null);
    try {
      const by_hand = source.kind === "manual" // the feed, rule and element a person names for a defect of their own
        ? { feed: feed.trim() || null, rule_key: ruleKey.trim() || null, element_key: elementKey.trim() || null } : {};
      const got = await raiseDefect({ source_kind: source.kind, source_ref: source.ref, title: title.trim(), description,
                                      severity: severity === "" ? null : severity, ...by_hand }, devUser);
      setAnswer(got);
      if (got.outcome === "raised") onRaised?.(got.defect);
    } catch (err: unknown) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  };

  if (!open) {
    return <Button size="xs" variant="default" onClick={() => setOpen(true)}>{label}</Button>;
  }
  const done = answer !== null && answer.outcome !== "source_not_found";
  return (
    <section role="dialog" aria-label={label} data-testid="raise-defect"
             style={{ border: "1px solid var(--amz-line)", borderRadius: 6, padding: 12, marginTop: 8, background: "var(--amz-panel)",
                      maxWidth: 560 }}>
      <Text fw={600}>Raise a defect</Text>
      <Text size="sm" className="muted" mb="xs">
        The evidence (rows, rule, counts, load, dates) is copied from the data when you press Raise. You write what is wrong.
      </Text>
      {source.ref !== null && source.kind !== "manual" && !done && (
        <Button size="xs" variant="default" mb="xs" disabled={drafting || busy} onClick={() => void draft()}>
          {drafting ? "Drafting…" : "Draft with the agent"}
        </Button>
      )}
      {drafted && (
        <Text size="sm" className="muted" mb="xs" role="status" data-testid="draft-note">
          Drafted by the DefectDrafterAgent from the evidence. Read it, change what is not right, then press Raise: the agent
          raises nothing.
        </Text>
      )}
      {draftRefused && <Alert role="alert" color="red" mb="xs">{draftRefused}</Alert>}
      <TextInput label="Title" value={title} maxLength={200} required disabled={done}
                 onChange={(e) => setTitle(e.currentTarget.value)} />
      <Textarea mt="xs" label="What is wrong" value={description} rows={4} maxLength={4000} disabled={done}
                onChange={(e) => setDescription(e.currentTarget.value)} />
      {source.kind === "manual" && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <TextInput mt="xs" label="Feed (code or id, optional)" value={feed} disabled={done} onChange={(e) => setFeed(e.currentTarget.value)} />
          <TextInput mt="xs" label="Rule key (optional)" value={ruleKey} disabled={done} onChange={(e) => setRuleKey(e.currentTarget.value)} />
          <TextInput mt="xs" label="Element key (optional)" value={elementKey} disabled={done}
                     onChange={(e) => setElementKey(e.currentTarget.value)} />
        </div>
      )}
      <NativeSelect mt="xs" label="Severity" value={severity} disabled={done}
                    onChange={(e) => setSeverity(e.currentTarget.value as DefectSeverity | "")}
                    data={[{ value: "", label: "Default from the impact" }, ...DEFECT_SEVERITIES.map((s) => ({ value: s, label: s }))]} />
      {error && <Alert role="alert" color="red" mt="xs">{error}</Alert>}
      {answer?.outcome === "source_not_found" && <Alert role="alert" color="red" mt="xs">{answer.reason}</Alert>}
      {answer?.outcome === "already_open" && (
        <Alert role="status" color="blue" mt="xs">
          <a href={`#/defects/${answer.defect_id}`}>{answer.number}</a> is already open for this source ({answer.status.replaceAll("_", " ")}).
          This occurrence was added to its timeline.
        </Alert>
      )}
      {answer?.outcome === "raised" && (
        <Alert role="status" color="green" mt="xs">
          Raised <a href={`#/defects/${answer.defect.id}`}>{answer.defect.number}</a> ({answer.defect.severity}).
          {answer.told.length > 0 && ` ${answer.told.length === 1 ? "One person was" : `${answer.told.length} people were`} told.`}
        </Alert>
      )}
      <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
        {!done && <Button size="xs" disabled={busy || title.trim() === ""} onClick={() => void raise()}>Raise</Button>}
        <Button size="xs" variant="default" disabled={busy} onClick={close}>{done ? "Close" : "Cancel"}</Button>
      </div>
    </section>
  );
}
