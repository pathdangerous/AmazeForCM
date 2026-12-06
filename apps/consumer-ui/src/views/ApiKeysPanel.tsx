import { Alert, Button, Text, TextInput, Title } from "@mantine/core";
import { useEffect, useState } from "react";
import DataGrid from "../../../ui-shared/DataGrid";
import { StatusChip } from "../../../ui-shared/phase711";
import {
  apiDataPath, createApiKey, describeError, describeRefusal, listApiKeys, Refused, revokeApiKey,
  type ApiKeyInfo, type SavedQuery,
} from "../api";
import { formatUtc } from "../format";

// Save as API (phase 7.34, T2): the owner's keys for one saved query. A new key is shown once, here, and is never read again.
export default function ApiKeysPanel({ row, devUser }: { row: SavedQuery; devUser: string }) {
  const [keys, setKeys] = useState<ApiKeyInfo[] | null>(null);
  const [label, setLabel] = useState("API key");
  const [fresh, setFresh] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  function failed(err: unknown) {
    setMessage(err instanceof Refused ? describeRefusal(err.detail) : describeError(err));
  }

  async function reload() {
    try { setKeys((await listApiKeys(row.id, devUser)).keys); } catch (err) { failed(err); }
  }

  useEffect(() => { void reload(); }, [row.id, devUser]); // eslint-disable-line react-hooks/exhaustive-deps

  async function create() {
    setBusy(true);
    setMessage(null);
    try {
      const made = await createApiKey(row.id, label.trim() || "API key", devUser);
      setFresh(made.key);
      setCopied(false);
      await reload();
    } catch (err) { failed(err); }
    finally { setBusy(false); }
  }

  async function revoke(key: ApiKeyInfo) {
    setBusy(true);
    setMessage(null);
    try {
      await revokeApiKey(key.id, devUser);
      await reload();
    } catch (err) { failed(err); }
    finally { setBusy(false); }
  }

  async function copy() {
    if (!fresh) return;
    try {
      await navigator.clipboard.writeText(fresh);
      setCopied(true);
    } catch { setMessage("The key could not be copied. Select it and copy it by hand."); }
  }

  return (
    <section className="api-keys" data-testid="api-keys" aria-labelledby="api-keys-heading">
      <Title order={3} id="api-keys-heading">API for "{row.name}"</Title>
      <Text size="sm">Another system can get this query's latest data by calling:</Text>
      <code data-testid="api-call">{`GET ${apiDataPath(row.id)}`}</code>
      <Text size="sm">with the header <code>X-Api-Key</code>. Use <code>format=csv</code> or <code>format=txt</code> for those formats. The call runs as you, with your access at the time of the call.</Text>
      {message && <Alert role="alert" color="var(--amz-info)">{message}</Alert>}

      {fresh && <Alert color="var(--amz-info)" data-testid="api-key-new" title="Your new API key">
        <Text size="sm">This key is shown once. Copy it now.</Text>
        <code className="api-key-secret">{fresh}</code>
        <div className="query-actions">
          <Button size="xs" onClick={() => void copy()}>Copy</Button>
          <Button size="xs" variant="default" onClick={() => setFresh(null)}>Done</Button>
          {copied && <Text size="sm" role="status">Copied.</Text>}
        </div>
      </Alert>}

      <div className="query-actions">
        <TextInput label="Key label" value={label} maxLength={80} onChange={(e) => setLabel(e.currentTarget.value)} />
        <Button data-testid="api-key-create" disabled={busy} onClick={() => void create()}>Create API key</Button>
      </div>

      {keys && keys.length === 0 && <Text size="sm" data-testid="api-keys-empty">No keys yet.</Text>}
      {keys && keys.length > 0 && <DataGrid<ApiKeyInfo> rows={keys} rowKey={(k) => k.id} pageSize={50} filters={false} sortable={false}
        showPagination={false} aria-label="API keys" rowProps={(k) => ({ "data-testid": `api-key-${k.id}` })}
        columns={[
          { key: "label", label: "Label", value: (k) => k.label },
          { key: "created", label: "Created", value: (k) => formatUtc(k.created_at) },
          { key: "last", label: "Last used", value: (k) => (k.last_used_at ? formatUtc(k.last_used_at) : "Never") },
          { key: "state", label: "State", value: (k) => (k.revoked ? "Revoked" : "Active"),
            render: (k) => <StatusChip tone={k.revoked ? "neutral" : "good"}>{k.revoked ? "Revoked" : "Active"}</StatusChip> },
          { key: "actions", label: "Actions", value: () => "", render: (k) => (k.revoked ? null :
              <Button size="xs" variant="default" disabled={busy} onClick={() => void revoke(k)}>Revoke</Button>) },
        ]} emptyMessage="" />}
    </section>
  );
}
