import { Alert, Button, Group, NativeSelect, Table, Text, TextInput, Title } from "@mantine/core";
import { useEffect, useState } from "react";
import { apiGet, apiPost, describeError, type GoldHierarchyT, type GoldRulesSavedT, type GoldRulesShownT, type User } from "../api";
import { formatWhen } from "../theme";

// Phase 7.37c, T5 (plan docs/plans/phase-7.37c.md, 14 to 17 and 25): Masters -> Gold copy rules. Who wins over whom, on what
// field: a default provider order and per-element overrides. The first provider in an order with a value wins; a blank
// falls through; a provider not in the order never wins. A person's setting: the backend team saves the whole set as the
// next version (the gold copy of every security is recomputed then); every backend role reads it and every version. The
// server names what it refuses (an unknown element or provider, a provider twice).
const NAMES: Record<string, string> = { bloomberg: "Bloomberg", refinitiv: "Refinitiv" };
const named = (p: string) => NAMES[p] ?? p;
const orderText = (order: string[]) => order.map(named).join(", then ");

type Row = { element: string; order: string[] }; // order: one slot per provider, "" for none

function slots(order: string[], size: number): string[] {
  return Array.from({ length: size }, (_, i) => order[i] ?? "");
}

function OrderSelects({ order, providers, onChange }: {
  order: string[]; providers: string[]; onChange: (order: string[]) => void;
}) {
  return (
    <Group gap="xs" wrap="nowrap">
      {order.map((value, i) => (
        <NativeSelect key={i} size="xs" aria-label={`Provider ${i + 1}`} data-testid={`gold-order-${i + 1}`} value={value}
                      data={[{ value: "", label: "(none)" }, ...providers.map((p) => ({ value: p, label: named(p) }))]}
                      onChange={(ev) => onChange(order.map((v, j) => (j === i ? ev.currentTarget.value : v)))} />
      ))}
    </Group>
  );
}

function Version({ v }: { v: GoldHierarchyT }) {
  const overrides = Object.entries(v.overrides);
  return (
    <li>
      Version {v.version} · {v.decided_by} · {formatWhen(v.created_at)} · default {orderText(v.default_order)}
      {overrides.length > 0 && ` · ${overrides.map(([e, o]) => `${e}: ${orderText(o)}`).join("; ")}`}
    </li>
  );
}

export default function GoldRulesView({ devUser, me }: { devUser: string; me: User | null }) {
  const [answer, setAnswer] = useState<GoldRulesShownT | null>(null);
  const [reads, setReads] = useState(0);
  const [draft, setDraft] = useState<{ order: string[]; rows: Row[] } | null>(null);
  const [newElement, setNewElement] = useState("");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const maySet = !!me && me.roles.includes("backend_team");

  useEffect(() => {
    let live = true;
    apiGet<GoldRulesShownT>("/api/amaze/masters/gold-rules", devUser)
      .then((a) => { if (live) setAnswer(a); })
      .catch((err: unknown) => { if (live) setError(describeError(err)); });
    return () => { live = false; };
  }, [devUser, reads]);

  if (!answer) {
    return error ? <Alert color="red" variant="light" role="alert" data-testid="gold-rules-error">{error}</Alert>
                 : <Text>Loading…</Text>;
  }
  const { current, providers } = answer;
  const size = providers.length;

  const edit = () => {
    setNote(null);
    setError(null);
    setDraft({ order: slots(current.default_order, size),
               rows: Object.entries(current.overrides).map(([element, order]) => ({ element, order: slots(order, size) })) });
  };
  const setRow = (element: string, order: string[]) =>
    setDraft((d) => d && { ...d, rows: d.rows.map((r) => (r.element === element ? { ...r, order } : r)) });
  const addRow = () => {
    const element = newElement.trim();
    if (!element || !draft || draft.rows.some((r) => r.element === element)) return;
    setDraft({ ...draft, rows: [...draft.rows, { element, order: [...draft.order] }] });
    setNewElement("");
  };
  const save = async () => {
    if (!draft) return;
    setBusy(true);
    setError(null);
    setNote(null);
    const body = { default_order: draft.order.filter(Boolean),
                   overrides: Object.fromEntries(draft.rows.map((r) => [r.element, r.order.filter(Boolean)])) };
    try {
      const saved = await apiPost<GoldRulesSavedT>("/api/amaze/masters/gold-rules", body, devUser);
      setNote(saved.outcome === "gold_rules_saved"
        ? `Saved as version ${saved.version.version}: ${saved.gold} gold value${saved.gold === 1 ? "" : "s"} changed.`
        : "Nothing changed.");
      setDraft(null);
      setReads((n) => n + 1);
    } catch (err: unknown) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div data-testid="gold-rules-view">
      <Title order={1}>Gold copy rules</Title>
      <Text size="sm" className="muted" mb="sm">
        Who wins over whom, on what field. For each field the first provider in its order that has a value gives the gold
        copy; a blank value falls through to the next; a provider left out never wins.
      </Text>
      <Text size="sm" data-testid="gold-rules-current">
        Version {current.version}, by {current.decided_by}, {formatWhen(current.created_at)}.
      </Text>
      {!draft && (
        <>
          <Text size="sm" mt="xs">Every field: <span data-testid="gold-rules-default">{orderText(current.default_order)}</span></Text>
          <Title order={3} mt="sm">Fields with their own order</Title>
          {Object.keys(current.overrides).length === 0 && <Text size="sm" className="muted">None.</Text>}
          {Object.keys(current.overrides).length > 0 && (
            <Table verticalSpacing="xs" data-testid="gold-rules-overrides">
              <Table.Thead><Table.Tr><Table.Th>Field (glossary element)</Table.Th><Table.Th>Order</Table.Th></Table.Tr></Table.Thead>
              <Table.Tbody>
                {Object.entries(current.overrides).map(([element, order]) => (
                  <Table.Tr key={element} data-testid={`gold-rule-${element}`}>
                    <Table.Td><code>{element}</code></Table.Td><Table.Td>{orderText(order)}</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          )}
          {maySet && <Button variant="default" size="xs" mt="sm" data-testid="gold-rules-edit" onClick={edit}>Edit</Button>}
        </>
      )}
      {draft && (
        <div data-testid="gold-rules-form" style={{ marginTop: 12 }}>
          <Text size="sm" fw={600}>Every field</Text>
          <div data-testid="gold-default-edit">
            <OrderSelects order={draft.order} providers={providers} onChange={(order) => setDraft({ ...draft, order })} />
          </div>
          <Text size="sm" fw={600} mt="sm">Fields with their own order</Text>
          <Table verticalSpacing="xs">
            <Table.Tbody>
              {draft.rows.map((r) => (
                <Table.Tr key={r.element} data-testid={`gold-override-${r.element}`}>
                  <Table.Td><code>{r.element}</code></Table.Td>
                  <Table.Td><OrderSelects order={r.order} providers={providers} onChange={(order) => setRow(r.element, order)} /></Table.Td>
                  <Table.Td>
                    <Button variant="default" size="xs" data-testid="gold-override-remove"
                            onClick={() => setDraft({ ...draft, rows: draft.rows.filter((x) => x.element !== r.element) })}>
                      Remove
                    </Button>
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
          <Group gap="xs" align="end" mt="xs">
            <TextInput size="xs" label="Glossary element" placeholder="for example eqy_beta" value={newElement}
                       onChange={(ev) => setNewElement(ev.currentTarget.value)} data-testid="gold-new-element" />
            <Button variant="default" size="xs" data-testid="gold-override-add" onClick={addRow}
                    disabled={!newElement.trim()}>Add a field</Button>
          </Group>
          <Group gap="xs" mt="sm">
            <Button size="xs" data-testid="gold-rules-save" disabled={busy} onClick={save}>Save as the next version</Button>
            <Button variant="default" size="xs" disabled={busy} onClick={() => setDraft(null)}>Cancel</Button>
          </Group>
        </div>
      )}
      {note && <Text role="status" mt="xs" data-testid="gold-rules-note">{note}</Text>}
      {error && <Alert color="red" variant="light" role="alert" mt="xs" data-testid="gold-rules-error">{error}</Alert>}
      <Title order={3} mt="md">Versions</Title>
      <ul data-testid="gold-rules-versions">
        {[...answer.versions].reverse().map((v) => <Version key={v.version} v={v} />)}
      </ul>
    </div>
  );
}
