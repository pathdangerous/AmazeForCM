import { Alert, Button, Text } from "@mantine/core";
import { useEffect, useState } from "react";
import { apiGet, apiPost, describeError, type StakeholdersAnswer, type StakeholdersT, type User } from "../api";
import { formatWhen } from "../theme";

// Phase 7.31b, T3 and T4: "Stakeholders" in the feed page's Schedule section and in the onboarding's Schedule & SLA step (plan
// docs/plans/phase-7.31b.md, assumptions 15 to 17). The people the feed is for: app users and contacts. At go-live each gets
// the onboarding summary: in-app, or recorded "external, not sent" for a contact with no app user. Native checkboxes.
export default function StakeholdersPanel({ feedId, me, devUser, people, onSaved }: {
  feedId: string; me: User | null; devUser: string; people: Record<string, string>; onSaved?: () => void;
}) {
  const [answer, setAnswer] = useState<StakeholdersAnswer | null>(null);
  const [reads, setReads] = useState(0);
  const [draft, setDraft] = useState<{ users: string[]; contacts: string[] } | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const maySet = !!me && me.roles.includes("backend_team");

  useEffect(() => {
    let live = true;
    apiGet<StakeholdersAnswer>(`/api/amaze/feeds/${feedId}/stakeholders`, devUser)
      .then((a) => { if (live) { setAnswer(a); setError(null); } })
      .catch((err: unknown) => { if (live) setError(describeError(err)); });
    return () => { live = false; };
  }, [feedId, devUser, reads]);

  const current = answer?.outcome === "stakeholders_shown" ? answer.current : null;
  const contactName = (id: string | null) => answer?.contacts.find((c) => c.contact_id === id)?.name ?? id ?? "?";
  const names = current ? [...current.users.map((u) => people[u] ?? u), ...current.contacts.map(contactName)] : [];
  const toggle = (key: "users" | "contacts", id: string, on: boolean) =>
    setDraft((d) => (d ? { ...d, [key]: on ? [...d[key], id] : d[key].filter((x) => x !== id) } : d));

  const save = async () => {
    if (!draft) return;
    setBusy(true);
    setError(null);
    try {
      const saved = await apiPost<{ outcome: "stakeholders_saved"; stakeholders: StakeholdersT }>(
        `/api/amaze/feeds/${feedId}/stakeholders`, draft, devUser);
      setNote(`Saved as version ${saved.stakeholders.version}.`);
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
    <div data-testid="stakeholders-panel" style={{ marginTop: 12 }}>
      <h3 style={{ margin: "8px 0 4px" }}>Stakeholders</h3>
      {answer && (
        <Text size="sm" data-testid="stakeholders-current">
          {names.length ? `Told at each go-live: ${names.join(", ")}` : "No stakeholders set: nobody is sent the onboarding summary."}
        </Text>
      )}
      {current && <p className="muted" data-testid="stakeholders-who">Version {current.version}, set by {people[current.decided_by] ?? current.decided_by} on {formatWhen(current.created_at)}</p>}
      {note && <Text role="status" data-testid="stakeholders-note">{note}</Text>}
      {maySet && answer && !draft && (
        <Button variant="default" size="xs" data-testid="stakeholders-change"
                onClick={() => { setNote(null); setDraft({ users: current?.users ?? [], contacts: current?.contacts ?? [] }); }}>
          {current ? "Change stakeholders" : "Set stakeholders"}
        </Button>
      )}
      {draft && answer && (
        <fieldset data-testid="stakeholders-form" style={{ marginBottom: 8 }}>
          <legend>Who hears when this feed is onboarded</legend>
          {answer.users.map((u) => (
            <label key={u} style={{ display: "block" }}>
              <input type="checkbox" data-testid={`stakeholder-user-${u}`} checked={draft.users.includes(u)}
                     onChange={(e) => toggle("users", u, e.currentTarget.checked)} /> {people[u] ?? u}
            </label>
          ))}
          {answer.contacts.map((c) => (
            <label key={c.contact_id} style={{ display: "block" }}>
              <input type="checkbox" data-testid={`stakeholder-contact-${c.name}`} checked={draft.contacts.includes(c.contact_id)}
                     onChange={(e) => toggle("contacts", c.contact_id, e.currentTarget.checked)} />{" "}
              {c.name} ({c.organisation}){c.user_id ? "" : ", recorded, not sent"}
            </label>
          ))}
          <Button data-testid="stakeholders-save" disabled={busy} onClick={save} mr="xs" mt="xs">Save stakeholders</Button>
          <Button variant="default" mt="xs" onClick={() => setDraft(null)}>Cancel</Button>
        </fieldset>
      )}
      {answer?.outcome === "stakeholders_shown" && answer.sent.length > 0 && (
        <ul data-testid="stakeholders-sent" style={{ margin: "4px 0", paddingLeft: 18 }}>
          {answer.sent.map((s, i) => (
            <li key={`${s.go_live_id}-${i}`}>
              Onboarding summary to {s.contact_id ? contactName(s.contact_id) : (people[s.user_id ?? ""] ?? s.user_id)},{" "}
              {s.channel === "external_pending" ? `external, not sent (${s.email})` : "in the app"}, {formatWhen(s.sent_at)}
            </li>
          ))}
        </ul>
      )}
      {error && <Alert color="red" variant="light" role="alert" data-testid="stakeholders-error" mt="xs">{error}</Alert>}
    </div>
  );
}
