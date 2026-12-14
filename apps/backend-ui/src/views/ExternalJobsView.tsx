import { Alert, Button, Select, Table, Text, Title } from "@mantine/core";
import { useEffect, useState } from "react";
import {
  apiGet, apiPost, describeError, type ExternalJobEditT, type ExternalJobRunT, type ExternalJobsAnswer, type ExternalJobT,
  type User,
} from "../api";
import { formatWhen } from "../theme";

// Phase 7.41, T4: Operate -> External jobs (plan docs/plans/phase-7.41.md, assumption 13). The jobs Amaze does not run (an
// upstream system's batch) that a feed may wait for; each reports its runs to POST /api/external/jobs/{code}/runs with the
// service key. Every backend role reads; the backend team adds and edits (an edit is a new version; the code is fixed). The
// owner team is a searchable Mantine Select (CLAUDE.md's exception). Each job shows its last 7 reports, newest first.
type Draft = ExternalJobEditT & { code: string };
const EMPTY: Draft = { code: "", name: "", owner_team_id: "", description: null };
const CODE = /^[A-Z0-9][A-Z0-9_.-]{0,63}$/; // the database's check

export function externalJobErrors(d: Draft, adding: boolean): string[] {
  const out: string[] = [];
  if (adding && !CODE.test(d.code.trim())) out.push("A code (upper-case letters, digits, '_', '.' or '-'; no spaces)");
  if (!d.name.trim()) out.push("A name");
  if (!d.owner_team_id) out.push("An owner team");
  if ((d.description ?? "").trim().length > 1000) out.push("A description of at most 1000 characters");
  return out;
}

function Report({ code, run }: { code: string; run: ExternalJobRunT }) {
  return (
    <li data-testid={`external-job-report-${code}`} className={run.outcome === "failed" ? "bad" : undefined}>
      {run.business_date} {run.outcome} at {formatWhen(run.reported_at)}
    </li>
  );
}

export default function ExternalJobsView({ devUser, me }: { devUser: string; me: User | null }) {
  const [answer, setAnswer] = useState<ExternalJobsAnswer | null>(null);
  const [reads, setReads] = useState(0);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [editing, setEditing] = useState<ExternalJobT | null>(null); // null: a new job
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const mayEdit = !!me && me.roles.includes("backend_team");

  useEffect(() => {
    if (!devUser) return;
    let live = true;
    apiGet<ExternalJobsAnswer>("/api/amaze/external-jobs", devUser)
      .then((a) => { if (live) { setAnswer(a); setError(null); } })
      .catch((err: unknown) => { if (live) setError(describeError(err)); });
    return () => { live = false; };
  }, [devUser, reads]);

  const open = (job: ExternalJobT | null) => {
    setNote(null);
    setError(null);
    setEditing(job);
    setDraft(job ? { code: job.code, name: job.name, owner_team_id: job.owner_team_id, description: job.description }
                 : { ...EMPTY });
  };
  const patch = (p: Partial<Draft>) => setDraft((d) => (d ? { ...d, ...p } : d));
  const errors = draft ? externalJobErrors(draft, !editing) : [];

  const save = async () => {
    if (!draft) return;
    setBusy(true);
    setError(null);
    try {
      const edit: ExternalJobEditT = { name: draft.name.trim(), owner_team_id: draft.owner_team_id,
                                       description: draft.description && draft.description.trim() ? draft.description.trim() : null };
      const saved = await apiPost<{ outcome: "external_job_saved"; job: ExternalJobT }>(
        editing ? `/api/amaze/external-jobs/${editing.job_id}` : "/api/amaze/external-jobs",
        editing ? edit : { code: draft.code.trim(), ...edit }, devUser);
      setNote(`${saved.job.code}: saved as version ${saved.job.version}.`);
      setDraft(null);
      setReads((n) => n + 1);
    } catch (err: unknown) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section data-testid="external-jobs-page">
      <div className="breadcrumbs"><a href="#/overview">Home</a> / Operate / External jobs</div>
      <Title order={2}>External jobs</Title>
      <Text c="dimmed" size="sm" mb="sm">
        Jobs that Amaze does not run, such as an upstream system's batch. A feed that depends on one waits until the job reports
        it finished for the feed's business date. A job reports each run with the service key.
      </Text>
      {note && <Text role="status" data-testid="external-jobs-note">{note}</Text>}
      {mayEdit && !draft && <Button data-testid="external-job-add" mb="sm" onClick={() => open(null)}>Add external job</Button>}
      {draft && (
        <fieldset data-testid="external-job-form" style={{ marginBottom: 12 }}>
          <legend>{editing ? `Edit ${editing.code} (a new version)` : "Add external job"}</legend>
          {!editing && (
            <label style={{ display: "block" }}>Code{" "}
              <input data-testid="external-job-code" value={draft.code} maxLength={64}
                     onChange={(e) => patch({ code: e.currentTarget.value })} />
            </label>
          )}
          <label style={{ display: "block" }}>Name{" "}
            <input data-testid="external-job-name" value={draft.name} maxLength={200}
                   onChange={(e) => patch({ name: e.currentTarget.value })} />
          </label>
          <Select label="Owner team" data-testid="external-job-owner" searchable maw={360} mt="xs"
                  placeholder="Search teams" nothingFoundMessage="No matching team"
                  data={(answer?.teams ?? []).map((t) => ({ value: t.team_id, label: t.name }))}
                  value={draft.owner_team_id || null} onChange={(value) => patch({ owner_team_id: value ?? "" })} />
          <label style={{ display: "block" }}>Description (optional){" "}
            <input data-testid="external-job-description" value={draft.description ?? ""} maxLength={1000}
                   onChange={(e) => patch({ description: e.currentTarget.value })} />
          </label>
          {answer && answer.teams.length === 0 && (
            <Text size="sm" className="muted">No team yet: the backend team adds one under Govern, Teams.</Text>
          )}
          {errors.length > 0 && <Text size="sm" className="bad" data-testid="external-job-errors">Needed: {errors.join("; ")}</Text>}
          <Button data-testid="external-job-save" disabled={errors.length > 0 || busy} onClick={save} mr="xs" mt="xs">
            Save external job</Button>
          <Button variant="default" mt="xs" onClick={() => setDraft(null)}>Cancel</Button>
        </fieldset>
      )}
      {error && <Alert color="red" variant="light" role="alert" data-testid="external-jobs-error" mb="xs">{error}</Alert>}
      {answer && answer.jobs.length === 0 && (
        <Text className="muted" data-testid="external-jobs-empty">
          No external jobs yet. {mayEdit ? "Use Add external job to name one a feed can wait for."
                                         : "The backend team adds them with Add external job."}
        </Text>
      )}
      {answer && answer.jobs.length > 0 && (
        <Table.ScrollContainer minWidth={820}>
          <Table data-testid="external-jobs-table" verticalSpacing="xs">
            <Table.Thead>
              <Table.Tr><Table.Th>Code</Table.Th><Table.Th>Name</Table.Th><Table.Th>Owner team</Table.Th>
                <Table.Th>Last 7 reports</Table.Th><Table.Th>Version</Table.Th>
                {mayEdit && <Table.Th><span className="sr-only">Edit</span></Table.Th>}</Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {answer.jobs.map(({ job, owner_team, last_reports }) => (
                <Table.Tr key={job.job_id} data-testid={`external-job-row-${job.code}`}>
                  <Table.Td>{job.code}</Table.Td>
                  <Table.Td>{job.name}{job.description && <Text size="xs" className="muted">{job.description}</Text>}</Table.Td>
                  <Table.Td>{owner_team}</Table.Td>
                  <Table.Td>{last_reports.length === 0 ? <span className="muted">No report yet</span> : (
                    <ul style={{ margin: 0, paddingLeft: 16 }}>
                      {last_reports.slice(0, 7).map((r) => <Report key={r.id} code={job.code} run={r} />)}
                    </ul>
                  )}</Table.Td>
                  <Table.Td>{job.version}, {job.decided_by}, {formatWhen(job.created_at)}</Table.Td>
                  {mayEdit && <Table.Td><Button variant="default" size="xs" aria-label={`Edit ${job.code}`}
                                                onClick={() => open(job)} disabled={!!draft}>Edit</Button></Table.Td>}
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      )}
    </section>
  );
}
