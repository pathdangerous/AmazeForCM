import { Alert, Button, Text, Title } from "@mantine/core";
import { useEffect, useState } from "react";
import { apiGet, apiPost, describeError, type ConflictDecidedT, type ConflictsListedT, type ConflictT, type User } from "../api";
import { formatWhen } from "../theme";

// Phase 7.37b, T3 (plan docs/plans/phase-7.37b.md, A11 to A15): Masters -> Match conflicts. A record whose identifiers name more
// than one security is held, not mastered: each conflict shows what each identifier named. The backend team decides, once:
// Same as <internal ID>, or New security (offered only where the record's FIGI is no security's yet). Every backend role reads.
const STEP_LABEL: Record<string, string> = {
  provider_id: "The provider's own id (FIGI)", figi: "FIGI", isin_mic: "ISIN and primary MIC", sedol1: "SEDOL1",
  cusip_country: "CUSIP and country",
};
// Phase 7.37c: a Refinitiv record's own id is its PERM_ID.
const idName = (c: ConflictT) => (c.provider === "refinitiv" ? "PERM_ID" : "FIGI");

function Pointed({ conflict }: { conflict: ConflictT }) {
  return (
    <ul data-testid="conflict-pointed" style={{ margin: "4px 0", paddingLeft: 18 }}>
      {conflict.pointed.map((p) => (
        <li key={p.step}>
          {p.step === "provider_id" ? `The provider's own id (${idName(conflict)})` : STEP_LABEL[p.step] ?? p.step} ({Object.values(p.identifiers).join(", ")}):{" "}
          {p.internal_ids.length === 0 ? "no security" : p.internal_ids.map((id, i) => (
            <span key={id}>{i > 0 && ", "}<a href={`#/masters/${id}`}>{id}</a></span>
          ))}
        </li>
      ))}
    </ul>
  );
}

export default function ConflictsView({ devUser, me, people }: { devUser: string; me: User | null; people: Record<string, string> }) {
  const [status, setStatus] = useState<"open" | "decided">("open");
  const [answer, setAnswer] = useState<ConflictsListedT | null>(null);
  const [reads, setReads] = useState(0);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const mayDecide = !!me && me.roles.includes("backend_team");

  useEffect(() => {
    let live = true;
    apiGet<ConflictsListedT>(`/api/amaze/masters/conflicts?status=${status}`, devUser)
      .then((a) => { if (live) setAnswer(a); })
      .catch((err: unknown) => { if (live) setError(describeError(err)); });
    return () => { live = false; };
  }, [devUser, status, reads]);

  const decide = async (conflict: ConflictT, body: { decision: "same_as"; internal_id: string } | { decision: "new_security" }) => {
    setBusy(true);
    setError(null);
    setNote(null);
    try {
      const done = await apiPost<ConflictDecidedT>(`/api/amaze/masters/conflicts/${conflict.id}/decision`, body, devUser);
      setNote(`Decided: the record is ${done.internal_id}.`);
      setReads((n) => n + 1);
    } catch (err: unknown) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div data-testid="conflicts-view">
      <Title order={1}>Match conflicts</Title>
      <Text size="sm" className="muted" mb="sm">
        A record whose identifiers name more than one security is not mastered until a person decides which security it is.
      </Text>
      <div role="radiogroup" aria-label="Show" style={{ display: "flex", gap: 16, marginBottom: 8 }}>
        {(["open", "decided"] as const).map((s) => (
          <label key={s}><input type="radio" name="conflict-status" checked={status === s} onChange={() => setStatus(s)} />{" "}
            {s === "open" ? "Open" : "Decided"}</label>
        ))}
      </div>
      {answer && (
        <Text size="sm" data-testid="conflicts-open">{answer.open === 1 ? "1 open conflict" : `${answer.open} open conflicts`}</Text>
      )}
      {note && <Text role="status" data-testid="conflicts-note">{note}</Text>}
      {error && <Alert color="red" variant="light" role="alert" data-testid="conflicts-error" mt="xs">{error}</Alert>}
      {answer && answer.conflicts.length === 0 && <Text mt="xs">No {status} conflict.</Text>}
      {answer?.conflicts.map((c) => (
        <section key={c.id} data-testid={`conflict-${c.id}`} style={{ borderTop: "1px solid var(--mantine-color-default-border)", marginTop: 12, paddingTop: 8 }}>
          <Text fw={600}>Row {c.row_number}: {String(c.record.NAME ?? "")} · {idName(c)} {c.provider_id}</Text>
          <Text size="xs" className="muted">Held from the load of {formatWhen(c.created_at)}</Text>
          <Pointed conflict={c} />
          {c.decision && (
            <Text size="sm" data-testid="conflict-decision">
              {c.decision.decision === "same_as" ? `Same as ${c.decision.internal_id}` : `New security ${c.decision.internal_id}`}
              {" "}· decided by {people[c.decision.decided_by] ?? c.decision.decided_by}, {formatWhen(c.decision.at)}
            </Text>
          )}
          {mayDecide && !c.decision && (
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 4 }}>
              {c.options.map((o) => (
                <Button key={o.internal_id} size="xs" variant="default" disabled={busy}
                        onClick={() => decide(c, { decision: "same_as", internal_id: o.internal_id })}>
                  Same as {o.internal_id}
                </Button>
              ))}
              {c.new_allowed && (
                <Button size="xs" variant="default" disabled={busy} onClick={() => decide(c, { decision: "new_security" })}>
                  New security
                </Button>
              )}
            </div>
          )}
        </section>
      ))}
    </div>
  );
}
