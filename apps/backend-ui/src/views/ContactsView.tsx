import { Alert, Button, NativeSelect, Table, Text, Title } from "@mantine/core";
import { useEffect, useState } from "react";
import { apiGet, apiPost, describeError, type ContactBody, type ContactT, type ContactsAnswer, type User } from "../api";
import { formatWhen } from "../theme";

// Phase 7.31b, T1: Govern -> Contacts (plan docs/plans/phase-7.31b.md, assumptions 2 to 5). The people an escalation or an
// onboarding summary may reach: ours (receiver) or the provider's (sender). Every backend role reads; the backend team adds
// and edits (an edit is a new version). A contact with an app user is told in-app; one without is recorded, never emailed.
const EMPTY: ContactBody = { name: "", email: "", organisation: "", side: "sender", user_id: null };
const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
const SIDE_LABEL = { receiver: "Receiver (us)", sender: "Sender (the provider)" } as const;

export function contactErrors(c: ContactBody): string[] {
  const out: string[] = [];
  if (!c.name.trim()) out.push("A name");
  if (!EMAIL.test(c.email.trim())) out.push("An email address (name@domain.example)");
  if (!c.organisation.trim()) out.push("An organisation");
  return out;
}

export default function ContactsView({ devUser, me, people }: { devUser: string; me: User | null; people: Record<string, string> }) {
  const [answer, setAnswer] = useState<ContactsAnswer | null>(null);
  const [reads, setReads] = useState(0);
  const [draft, setDraft] = useState<ContactBody | null>(null);
  const [editing, setEditing] = useState<string | null>(null); // contact_id, or null for a new contact
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const mayEdit = !!me && me.roles.includes("backend_team");

  useEffect(() => {
    if (!devUser) return;
    let live = true;
    apiGet<ContactsAnswer>("/api/amaze/contacts", devUser)
      .then((a) => { if (live) { setAnswer(a); setError(null); } })
      .catch((err: unknown) => { if (live) setError(describeError(err)); });
    return () => { live = false; };
  }, [devUser, reads]);

  const open = (contact: ContactT | null) => {
    setNote(null);
    setError(null);
    setEditing(contact?.contact_id ?? null);
    setDraft(contact ? { name: contact.name, email: contact.email, organisation: contact.organisation, side: contact.side,
                         user_id: contact.user_id } : { ...EMPTY });
  };
  const patch = (p: Partial<ContactBody>) => setDraft((d) => (d ? { ...d, ...p } : d));
  const errors = draft ? contactErrors(draft) : [];

  const save = async () => {
    if (!draft) return;
    setBusy(true);
    setError(null);
    try {
      const body = { ...draft, name: draft.name.trim(), email: draft.email.trim(), organisation: draft.organisation.trim() };
      const saved = await apiPost<{ outcome: "contact_saved"; contact: ContactT }>(
        editing ? `/api/amaze/contacts/${editing}` : "/api/amaze/contacts", body, devUser);
      setNote(`${saved.contact.name}: saved as version ${saved.contact.version}.`);
      setDraft(null);
      setReads((n) => n + 1);
    } catch (err: unknown) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section data-testid="contacts-page">
      <div className="breadcrumbs"><a href="#/overview">Home</a> / Govern / Contacts</div>
      <Title order={2}>Contacts</Title>
      <Text c="dimmed" size="sm" mb="sm">
        The people an SLA escalation or an onboarding summary may reach. A contact with an app user is told in the app; one
        without is recorded as "external, not sent": no email leaves Amaze.
      </Text>
      {note && <Text role="status" data-testid="contacts-note">{note}</Text>}
      {mayEdit && !draft && <Button data-testid="contact-add" mb="sm" onClick={() => open(null)}>Add contact</Button>}
      {draft && (
        <fieldset data-testid="contact-form" style={{ marginBottom: 12 }}>
          <legend>{editing ? "Edit contact (a new version)" : "Add contact"}</legend>
          <label style={{ display: "block" }}>Name{" "}
            <input data-testid="contact-name" value={draft.name} onChange={(e) => patch({ name: e.currentTarget.value })} />
          </label>
          <label style={{ display: "block" }}>Email{" "}
            <input type="email" data-testid="contact-email" value={draft.email} onChange={(e) => patch({ email: e.currentTarget.value })} />
          </label>
          <label style={{ display: "block" }}>Organisation{" "}
            <input data-testid="contact-organisation" value={draft.organisation}
                   onChange={(e) => patch({ organisation: e.currentTarget.value })} />
          </label>
          <NativeSelect label="Side" data-testid="contact-side" value={draft.side} maw={320}
                        data={[{ value: "receiver", label: SIDE_LABEL.receiver }, { value: "sender", label: SIDE_LABEL.sender }]}
                        onChange={(e) => patch({ side: e.currentTarget.value as ContactBody["side"] })} />
          <NativeSelect label="App user (optional)" data-testid="contact-user" value={draft.user_id ?? ""} maw={320}
                        data={[{ value: "", label: "None: record messages, do not deliver" },
                               ...(answer?.users ?? []).map((u) => ({ value: u, label: people[u] ?? u }))]}
                        onChange={(e) => patch({ user_id: e.currentTarget.value || null })} />
          {errors.length > 0 && <Text size="sm" className="bad" data-testid="contact-errors">Needed: {errors.join("; ")}</Text>}
          <Button data-testid="contact-save" disabled={errors.length > 0 || busy} onClick={save} mr="xs" mt="xs">Save contact</Button>
          <Button variant="default" mt="xs" onClick={() => setDraft(null)}>Cancel</Button>
        </fieldset>
      )}
      {error && <Alert color="red" variant="light" role="alert" data-testid="contacts-error" mb="xs">{error}</Alert>}
      {answer && answer.contacts.length === 0 && <Text className="muted" data-testid="contacts-empty">No contacts yet.</Text>}
      {answer && answer.contacts.length > 0 && (
        <Table.ScrollContainer minWidth={720}>
          <Table data-testid="contacts-table" verticalSpacing="xs">
            <Table.Thead>
              <Table.Tr><Table.Th>Name</Table.Th><Table.Th>Email</Table.Th><Table.Th>Organisation</Table.Th>
                <Table.Th>Side</Table.Th><Table.Th>App user</Table.Th><Table.Th>Version</Table.Th>
                {mayEdit && <Table.Th><span className="sr-only">Edit</span></Table.Th>}</Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {answer.contacts.map((c) => (
                <Table.Tr key={c.contact_id} data-testid={`contact-row-${c.name}`}>
                  <Table.Td>{c.name}</Table.Td><Table.Td>{c.email}</Table.Td><Table.Td>{c.organisation}</Table.Td>
                  <Table.Td>{SIDE_LABEL[c.side]}</Table.Td>
                  <Table.Td>{c.user_id ? (people[c.user_id] ?? c.user_id) : "none (recorded, not sent)"}</Table.Td>
                  <Table.Td>{c.version}, {c.decided_by}, {formatWhen(c.created_at)}</Table.Td>
                  {mayEdit && <Table.Td><Button variant="default" size="xs" aria-label={`Edit ${c.name}`}
                                                onClick={() => open(c)} disabled={!!draft}>Edit</Button></Table.Td>}
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      )}
    </section>
  );
}
