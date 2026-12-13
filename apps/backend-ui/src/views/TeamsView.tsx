import { Alert, Button, MultiSelect, NativeSelect, Table, Text, Title } from "@mantine/core";
import { useEffect, useState } from "react";
import { apiGet, apiPost, describeError, type TeamBody, type TeamT, type TeamsAnswer, type User } from "../api";
import { formatWhen } from "../theme";

// Phase 7.39, T1: Govern -> Teams (plan docs/plans/phase-7.39.md, assumptions 7 and 18). Who an SLA level reaches: a team of
// app users and/or contacts, with a group email and an on-call number. Every backend role reads; the backend team adds and
// edits (an edit is a new version). The side is a native select. Phase 7.40, T5: members are picked in one searchable Mantine
// MultiSelect grouped App users and Contacts (CLAUDE.md's exception); option values "user:<id>" and "contact:<uuid>", the body
// posted is unchanged (users, contacts).
const EMPTY: TeamBody = { name: "", side: "receiver", group_email: null, on_call: null, users: [], contacts: [] };
const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
export const SIDE_LABEL = { receiver: "Our side", sender: "Provider side" } as const;

export function teamErrors(t: TeamBody): string[] {
  const out: string[] = [];
  if (!t.name.trim()) out.push("A name");
  if (t.group_email && t.group_email.trim() && !EMAIL.test(t.group_email.trim())) {
    out.push("A group email address (name@domain.example) or none");
  }
  if ((t.on_call ?? "").trim().length > 50) out.push("An on-call number of at most 50 characters");
  if (t.users.length + t.contacts.length === 0) out.push("At least one member (a user or a contact)");
  return out;
}

const blankToNull = (v: string | null) => (v && v.trim() ? v.trim() : null);

export default function TeamsView({ devUser, me, people }: { devUser: string; me: User | null; people: Record<string, string> }) {
  const [answer, setAnswer] = useState<TeamsAnswer | null>(null);
  const [reads, setReads] = useState(0);
  const [draft, setDraft] = useState<TeamBody | null>(null);
  const [editing, setEditing] = useState<string | null>(null); // team_id, or null for a new team
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const mayEdit = !!me && me.roles.includes("backend_team");

  useEffect(() => {
    if (!devUser) return;
    let live = true;
    apiGet<TeamsAnswer>("/api/amaze/teams", devUser)
      .then((a) => { if (live) { setAnswer(a); setError(null); } })
      .catch((err: unknown) => { if (live) setError(describeError(err)); });
    return () => { live = false; };
  }, [devUser, reads]);

  const contactName = (id: string) => answer?.contacts.find((c) => c.contact_id === id)?.name ?? id;
  const open = (team: TeamT | null) => {
    setNote(null);
    setError(null);
    setEditing(team?.team_id ?? null);
    setDraft(team ? { name: team.name, side: team.side, group_email: team.group_email, on_call: team.on_call,
                      users: [...team.users], contacts: [...team.contacts] } : { ...EMPTY });
  };
  const patch = (p: Partial<TeamBody>) => setDraft((d) => (d ? { ...d, ...p } : d));
  const memberOptions = [
    { group: "App users", items: (answer?.users ?? []).map((u) => ({ value: `user:${u}`, label: people[u] ?? u })) },
    { group: "Contacts", items: (answer?.contacts ?? []).map((c) => ({ value: `contact:${c.contact_id}`,
                                                                      label: `${c.name} (${c.organisation})` })) },
  ].filter((g) => g.items.length > 0);
  const picked = draft ? [...draft.users.map((u) => `user:${u}`), ...draft.contacts.map((c) => `contact:${c}`)] : [];
  const setMembers = (values: string[]) => patch({
    users: values.filter((v) => v.startsWith("user:")).map((v) => v.slice(5)),
    contacts: values.filter((v) => v.startsWith("contact:")).map((v) => v.slice(8)),
  });
  const errors = draft ? teamErrors(draft) : [];

  const save = async () => {
    if (!draft) return;
    setBusy(true);
    setError(null);
    try {
      const body: TeamBody = { ...draft, name: draft.name.trim(), group_email: blankToNull(draft.group_email),
                               on_call: blankToNull(draft.on_call) };
      const saved = await apiPost<{ outcome: "team_saved"; team: TeamT }>(
        editing ? `/api/amaze/teams/${editing}` : "/api/amaze/teams", body, devUser);
      setNote(`${saved.team.name}: saved as version ${saved.team.version}.`);
      setDraft(null);
      setReads((n) => n + 1);
    } catch (err: unknown) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  };

  const members = (t: TeamT) => [...t.users.map((u) => people[u] ?? u), ...t.contacts.map((c) => `${contactName(c)} (contact)`)];

  return (
    <section data-testid="teams-page">
      <div className="breadcrumbs"><a href="#/overview">Home</a> / Govern / Teams</div>
      <Title order={2}>Teams</Title>
      <Text c="dimmed" size="sm" mb="sm">
        The teams an SLA escalation reaches. In-app notices go to each member; email and SMS are recorded with the team's group
        email or on-call number and are not sent from Amaze.
      </Text>
      {note && <Text role="status" data-testid="teams-note">{note}</Text>}
      {mayEdit && !draft && <Button data-testid="team-add" mb="sm" onClick={() => open(null)}>Add team</Button>}
      {draft && (
        <fieldset data-testid="team-form" style={{ marginBottom: 12 }}>
          <legend>{editing ? "Edit team (a new version)" : "Add team"}</legend>
          <label style={{ display: "block" }}>Name{" "}
            <input data-testid="team-name" value={draft.name} onChange={(e) => patch({ name: e.currentTarget.value })} />
          </label>
          <NativeSelect label="Side" data-testid="team-side" value={draft.side} maw={320}
                        data={[{ value: "receiver", label: SIDE_LABEL.receiver }, { value: "sender", label: SIDE_LABEL.sender }]}
                        onChange={(e) => patch({ side: e.currentTarget.value as TeamBody["side"] })} />
          <label style={{ display: "block" }}>Group email (optional){" "}
            <input type="email" data-testid="team-email" value={draft.group_email ?? ""}
                   onChange={(e) => patch({ group_email: e.currentTarget.value })} />
          </label>
          <label style={{ display: "block" }}>On-call number (optional){" "}
            <input data-testid="team-on-call" value={draft.on_call ?? ""} maxLength={50}
                   onChange={(e) => patch({ on_call: e.currentTarget.value })} />
          </label>
          <MultiSelect label="Members" data-testid="team-members" searchable clearable maw={480} mt="xs"
                       placeholder="Search app users and contacts" nothingFoundMessage="No matching user or contact"
                       data={memberOptions} value={picked} onChange={setMembers} />
          {errors.length > 0 && <Text size="sm" className="bad" data-testid="team-errors">Needed: {errors.join("; ")}</Text>}
          <Button data-testid="team-save" disabled={errors.length > 0 || busy} onClick={save} mr="xs" mt="xs">Save team</Button>
          <Button variant="default" mt="xs" onClick={() => setDraft(null)}>Cancel</Button>
        </fieldset>
      )}
      {error && <Alert color="red" variant="light" role="alert" data-testid="teams-error" mb="xs">{error}</Alert>}
      {answer && answer.teams.length === 0 && (
        <Text className="muted" data-testid="teams-empty">
          No teams yet. {mayEdit ? "Use Add team to name who an SLA escalation reaches." : "The backend team adds them with Add team."}
        </Text>
      )}
      {answer && answer.teams.length > 0 && (
        <Table.ScrollContainer minWidth={820}>
          <Table data-testid="teams-table" verticalSpacing="xs">
            <Table.Thead>
              <Table.Tr><Table.Th>Name</Table.Th><Table.Th>Side</Table.Th><Table.Th>Group email</Table.Th>
                <Table.Th>On call</Table.Th><Table.Th>Members</Table.Th><Table.Th>Version</Table.Th>
                {mayEdit && <Table.Th><span className="sr-only">Edit</span></Table.Th>}</Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {answer.teams.map((t) => (
                <Table.Tr key={t.team_id} data-testid={`team-row-${t.name}`}>
                  <Table.Td>{t.name}</Table.Td><Table.Td>{SIDE_LABEL[t.side]}</Table.Td>
                  <Table.Td>{t.group_email ?? "not set"}</Table.Td><Table.Td>{t.on_call ?? "not set"}</Table.Td>
                  <Table.Td>{members(t).join(", ")}</Table.Td>
                  <Table.Td>{t.version}, {t.decided_by}, {formatWhen(t.created_at)}</Table.Td>
                  {mayEdit && <Table.Td><Button variant="default" size="xs" aria-label={`Edit ${t.name}`}
                                                onClick={() => open(t)} disabled={!!draft}>Edit</Button></Table.Td>}
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      )}
    </section>
  );
}
