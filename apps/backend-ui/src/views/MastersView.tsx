import { Alert, Badge, Button, Group, Table, Text, TextInput, Title } from "@mantine/core";
import { useEffect, useState } from "react";
import { ApiError, apiGet, describeError, type GoldSectionT, type SecuritiesListedT, type SecurityShownT } from "../api";
import { formatWhen } from "../theme";

// Phase 7.37a, T4 (plan docs/plans/phase-7.37a.md, A19): Masters -> Security master. Read only, every backend role. The list:
// our internal ID per security with its main fields and whether the latest load still had it; the search is the server's
// (internal ID, name, ticker or any identifier). The detail (#/masters/<internal ID>): Bhupen's sections in order, A as the
// cross-reference, then B, C, D, E and J; each field with its value, the load it came from and its versions.
function shown(value: unknown): string {
  return value === null || value === undefined || value === "" ? "-" : String(value);
}

// Phase 7.37c: who provides each value, by name.
const PROVIDER_NAMES: Record<string, string> = { bloomberg: "Bloomberg", refinitiv: "Refinitiv" };
const providerName = (p: string | null | undefined) => (p ? PROVIDER_NAMES[p] ?? p : "-");

function SecurityList({ devUser }: { devUser: string }) {
  const [q, setQ] = useState("");
  const [disagree, setDisagree] = useState(false);
  const [answer, setAnswer] = useState<SecuritiesListedT | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    const params = new URLSearchParams();
    if (q.trim()) params.set("q", q.trim());
    if (disagree) params.set("disagree", "true");
    const query = params.toString();
    apiGet<SecuritiesListedT>(`/api/amaze/masters/securities${query ? `?${query}` : ""}`, devUser)
      .then((a) => { if (live) { setAnswer(a); setError(null); } })
      .catch((err: unknown) => { if (live) setError(describeError(err)); });
    return () => { live = false; };
  }, [devUser, q, disagree]);

  return (
    <div data-testid="masters-list">
      <TextInput label="Search" placeholder="Internal ID, name, ticker or any identifier (ISIN, CUSIP, SEDOL, FIGI ...)"
                 value={q} onChange={(ev) => setQ(ev.currentTarget.value)} data-testid="securities-search" mb="xs" />
      <label style={{ display: "block", marginBottom: 8 }}>
        <input type="checkbox" checked={disagree} onChange={(ev) => setDisagree(ev.currentTarget.checked)}
               data-testid="securities-disagree" /> Only where providers disagree
      </label>
      {answer && (
        <Text size="sm" className="muted" data-testid="securities-count">
          {answer.total === 1 ? "1 security" : `${answer.total} securities`}
        </Text>
      )}
      {answer && answer.total === 0 && <Text mt="xs">No security matches. The master fills from the master source's released loads.</Text>}
      {answer && answer.total > 0 && (
        <Table.ScrollContainer minWidth={760}>
          <Table data-testid="securities-table" verticalSpacing="xs">
            <Table.Thead>
              <Table.Tr><Table.Th>Internal ID</Table.Th><Table.Th>Name</Table.Th><Table.Th>Ticker</Table.Th><Table.Th>ISIN</Table.Th>
                <Table.Th>Type</Table.Th><Table.Th>Country</Table.Th><Table.Th>Providers</Table.Th>
                <Table.Th>In latest load</Table.Th></Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {answer.securities.map((s) => (
                <Table.Tr key={s.internal_id} data-testid={`security-row-${s.internal_id}`}>
                  <Table.Td><a href={`#/masters/${s.internal_id}`}>{s.internal_id}</a></Table.Td>
                  <Table.Td>{shown(s.name)}</Table.Td><Table.Td>{shown(s.ticker)}</Table.Td><Table.Td>{shown(s.isin)}</Table.Td>
                  <Table.Td>{shown(s.security_type)}</Table.Td><Table.Td>{shown(s.country)}</Table.Td>
                  <Table.Td data-testid="security-providers"
                            title={s.disagree ? "Providers disagree on a value" : undefined}>{shown(s.providers)}</Table.Td>
                  <Table.Td>{s.in_latest_load ? "Yes" : "No"}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      )}
      {error && <Alert color="red" variant="light" role="alert" data-testid="masters-error">{error}</Alert>}
    </div>
  );
}

// Phase 7.37c, T5: one security's gold copy by Bhupen's sections, then "Other provider fields": each field's gold value and
// winner beside every provider's value, disagreements marked (a fill), and the gold history.
const COPIES = ["bloomberg", "refinitiv"];

function GoldView({ gold, loadLabel }: { gold: GoldSectionT[]; loadLabel: (id: string | null) => string }) {
  if (gold.length === 0) return <Text size="sm" className="muted" mt="sm">No gold copy yet.</Text>;
  return (
    <div data-testid="gold-view">
      {gold.map((s) => (
        <section key={s.section} data-testid={`gold-section-${s.section}`} style={{ marginTop: 16 }}>
          <Title order={3}>{s.section === "other" ? s.title : `${s.section} · ${s.title}`}</Title>
          <Table.ScrollContainer minWidth={860}>
            <Table verticalSpacing="xs">
              <Table.Thead>
                <Table.Tr><Table.Th>Field</Table.Th><Table.Th>Gold value</Table.Th><Table.Th>Winner</Table.Th>
                  {COPIES.map((p) => <Table.Th key={p}>{providerName(p)}</Table.Th>)}<Table.Th>History</Table.Th></Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {s.fields.map((f) => (
                  <Table.Tr key={f.element} data-testid={`gold-field-${f.element}`}>
                    <Table.Td><Text size="sm" fw={600}>{f.label}</Text>
                      {f.disagree && <Badge tt="none" size="sm" data-testid="gold-disagree"
                                            style={{ background: "#FFEDD5", color: "#9A3412" }}>Providers disagree</Badge>}
                    </Table.Td>
                    <Table.Td data-testid="gold-value">{shown(f.value)}</Table.Td>
                    <Table.Td data-testid="gold-winner">{providerName(f.provider)}</Table.Td>
                    {COPIES.map((p) => <Table.Td key={p} data-testid={`gold-${p}`}>{shown(f.values[p])}</Table.Td>)}
                    <Table.Td data-testid="gold-history">
                      {f.history.length <= 1 ? `${f.history.length} change${f.history.length === 1 ? "" : "s"}` : (
                        <details>
                          <summary>{f.history.length} changes</summary>
                          {f.history.map((h, i) => (
                            <div key={i}>{shown(h.value)} from {providerName(h.provider)} (rules v{h.hierarchy_version}, load of {loadLabel(h.load_id)})</div>
                          ))}
                        </details>
                      )}
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        </section>
      ))}
    </div>
  );
}

function SecurityDetail({ devUser, internalId }: { devUser: string; internalId: string }) {
  const [answer, setAnswer] = useState<SecurityShownT | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [view, setView] = useState<"copy" | "gold">("copy");

  useEffect(() => {
    let live = true;
    apiGet<SecurityShownT>(`/api/amaze/masters/securities/${encodeURIComponent(internalId)}`, devUser)
      .then((a) => { if (live) { setAnswer(a); setError(null); } })
      .catch((err: unknown) => {
        if (live) setError(err instanceof ApiError && err.status === 404 ? `Not found: no security ${internalId}.` : describeError(err));
      });
    return () => { live = false; };
  }, [devUser, internalId]);

  if (error) return <Alert color="red" variant="light" role="alert" data-testid="masters-error">{error}</Alert>;
  if (!answer) return <Text>Loading…</Text>;
  const received = new Map(answer.loads.map((l) => [l.id, l.received_at]));
  const loadLabel = (id: string | null) => {
    const at = id ? received.get(id) : null;
    return at ? formatWhen(at) : id ? id.slice(0, 8) : "-";
  };
  const gold = answer.gold ?? [];
  const goldName = gold.flatMap((s) => s.fields).find((f) => f.element === "name")?.value;
  const name = answer.sections.find((s) => s.section === "B")?.fields.find((f) => f.mnemonic === "NAME")?.value ?? goldName;

  return (
    <div data-testid={`security-${answer.internal_id}`}>
      <Text size="sm"><a href="#/masters">All securities</a></Text>
      <Title order={2} mt="xs">{answer.internal_id} · {shown(name)}</Title>
      <Text size="sm">
        Provider id ({answer.provider}): {answer.provider_id} · From <a href={`#/feed/${answer.feed_id}`} data-testid="security-feed">
          {answer.feed_code}</a> · In latest load: {answer.in_latest_load ? "Yes" : "No"}
      </Text>
      {answer.events.length > 0 && (
        <Text size="sm" data-testid="security-events">
          {answer.events.map((e) => `${e.event === "not_in_latest_load" ? "Not in the load of" : "Back in the load of"} ${loadLabel(e.load_id)}`).join(" · ")}
        </Text>
      )}
      {(answer.decisions ?? []).length > 0 && (  /* 7.37b: a person's decision on a match conflict that named it */
        <Text size="sm" data-testid="security-decisions">
          {answer.decisions!.map((d) => `Match conflict decided: ${d.decision === "same_as" ? "same as this security"
            : "a new security"} (load of ${loadLabel(d.load_id)}) by ${d.decided_by}, ${formatWhen(d.at)}`).join(" · ")}
        </Text>
      )}
      {(answer.providers ?? []).length > 0 && (  /* 7.37c: whose copy holds it */
        <Text size="sm" data-testid="security-providers-held">
          Held by: {answer.providers!.map(providerName).join(", ")}
        </Text>
      )}
      <Group gap="xs" mt="sm" role="group" aria-label="Which copy">
        <Button size="xs" variant={view === "copy" ? "filled" : "default"} aria-pressed={view === "copy"}
                data-testid="view-copy" onClick={() => setView("copy")}>Bloomberg copy</Button>
        <Button size="xs" variant={view === "gold" ? "filled" : "default"} aria-pressed={view === "gold"}
                data-testid="view-gold" onClick={() => setView("gold")}>Gold copy</Button>
      </Group>
      {view === "gold" && <GoldView gold={gold} loadLabel={loadLabel} />}
      {view === "copy" && answer.sections.map((s) => (
        <section key={s.section} data-testid={`master-section-${s.section}`} style={{ marginTop: 16 }}>
          <Title order={3}>{s.section} · {s.title}</Title>
          {s.fields.length === 0 && <Text size="sm" className="muted">No value delivered.</Text>}
          {s.fields.length > 0 && (
            <Table.ScrollContainer minWidth={760}>
              <Table verticalSpacing="xs">
                <Table.Thead>
                  <Table.Tr><Table.Th>{s.section === "A" ? "Identifier" : "Field"}</Table.Th><Table.Th>Value</Table.Th>
                    <Table.Th>From load</Table.Th><Table.Th>Versions</Table.Th></Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {s.fields.map((f) => (
                    <Table.Tr key={f.mnemonic} data-testid={`master-field-${s.section}-${f.mnemonic}`}>
                      <Table.Td><Text size="sm" fw={600}>{f.mnemonic}</Text><Text size="xs" className="muted">{f.description}</Text></Table.Td>
                      <Table.Td>{shown(f.value)}
                        {f.history.at(-1)?.invalid_reason && (  /* 7.37b: kept, never matched */
                          <Text size="xs" c="red" data-testid="field-invalid">Invalid: {f.history.at(-1)!.invalid_reason}</Text>
                        )}
                      </Table.Td>
                      <Table.Td data-testid="field-load">{loadLabel(f.load_id)}</Table.Td>
                      <Table.Td data-testid="field-history">
                        {f.history.length <= 1 ? `${f.history.length} version${f.history.length === 1 ? "" : "s"}` : (
                          <details>
                            <summary>{f.history.length} versions</summary>
                            {f.history.map((h) => (
                              <div key={h.version}>v{h.version} {shown(h.value)} ({loadLabel(h.load_id)})</div>
                            ))}
                          </details>
                        )}
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          )}
        </section>
      ))}
    </div>
  );
}

export default function MastersView({ devUser, internalId }: { devUser: string; internalId: string | null }) {
  return (
    <div data-testid="masters-view">
      <Title order={1}>Security master</Title>
      <Text size="sm" className="muted" mb="sm">
        Our own internal ID per security, from the master sources' released loads. Each provider keeps its own copy; the gold
        copy takes each field from the provider the gold copy rules put first. Read only.
      </Text>
      {internalId ? <SecurityDetail devUser={devUser} internalId={internalId} /> : <SecurityList devUser={devUser} />}
    </div>
  );
}
