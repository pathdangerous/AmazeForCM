import { Alert, Button, Text, Title } from "@mantine/core";
import { useEffect, useState } from "react";
import DataGrid from "../../../ui-shared/DataGrid";
import { CssDonut, LoadingSkeleton, SectionCard, StatusChip } from "../../../ui-shared/phase711";
import {
  ApiError, describeError, listSaved, productGet, productPath, type ProductPage, type SavedQuery,
} from "../api";
import { freshnessLine } from "../format";
import { formatWhen } from "../theme";
import GetData from "./GetData";

// A product's page (phase 7.27, S1): what the data is in business terms, when it was released, who owns it, how far to trust it, and
// what is in it. No rows are shown here: "Get this data" gives the whole table or a part of it. editId opens the builder on a
// saved query's chips (#/product/<code>/edit/<id>).
export default function ProductView({ devUser, code, editId }: { devUser: string; code: string; editId?: string }) {
  const [page, setPage] = useState<ProductPage | null>(null);
  const [edit, setEdit] = useState<SavedQuery | null>(null);
  const [editMissing, setEditMissing] = useState(false);
  const [missing, setMissing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!devUser) return;
    let current = true;
    setError(null);
    setMissing(false);
    (async () => {
      const loaded = await productGet<ProductPage>(productPath(code), devUser);
      if (!current) return;
      setPage(loaded);
      if (editId && loaded.access === "entitled") {
        const found = (await listSaved(devUser)).find((q) => q.id === editId && q.product_code === code);
        if (current) { setEdit(found ?? null); setEditMissing(!found); }
      }
    })().catch((err: unknown) => {
      if (!current) return;
      if (err instanceof ApiError && err.status === 404) setMissing(true);
      else setError(describeError(err));
    });
    return () => { current = false; };
  }, [devUser, code, editId, attempt]);

  const restricted = page?.access === "not_entitled_visible";
  const released = page?.freshness != null;
  const certification = !restricted ? page?.certification : null;
  const lineage = !restricted ? page?.lineage ?? [] : [];

  return <section className="product-page">
    <div className="breadcrumbs"><a href="#/catalogue">Back to the catalogue</a>{page && <> / {page.domain_label} / {page.name}</>}</div>
    {missing && <div className="empty" data-testid="product-missing">This product does not exist or was removed. <a href="#/catalogue">Back to the catalogue</a></div>}
    {error && <div className="amz-error"><Text className="bad" role="alert" data-testid="error">{error}</Text>
      <Button variant="default" mt="sm" onClick={() => setAttempt((value) => value + 1)}>Try again</Button></div>}
    {!page && !error && !missing && <LoadingSkeleton label="Loading the product..." />}
    {page && <>
      <section className="amz-card product-hero" data-testid="product-page">
        <div className="product-hero-main">
          <div className="product-tags">
            <span className="amz-chip" style={{ background: "#FEF1CC", color: "#5B4A12" }}>{page.domain_label}</span>
            <StatusChip>{page.visibility}</StatusChip>
            <StatusChip tone={restricted ? "attention" : "good"}>{restricted ? "Access restricted" : "You have access"}</StatusChip>
          </div>
          <Title order={2}>{page.name}</Title>
          <Text size="md">{page.description}</Text>
          <div className="product-metadata">
            <span data-testid="product-owner">Owner: <strong>{page.owner.name}</strong></span>
            <span data-testid="product-freshness">{freshnessLine(page.update_frequency, page.freshness?.released_at)}</span>
            {page.freshness && <span>{page.freshness.rows} rows · {page.columns.length} columns</span>}
          </div>
          {page.update_frequency && <span className="sr-only" data-testid="product-update-frequency">{page.update_frequency}</span>}
          {page.not_loaded && (page.not_loaded.ignored.length > 0 || page.not_loaded.waiting_for_glossary.length > 0
            || (page.not_loaded.on_hold ?? []).length > 0) && (
            <div data-testid="product-not-loaded">
              {page.not_loaded.ignored.length > 0 && <Text size="sm">{`Left out, not loaded: ${page.not_loaded.ignored.join(", ")}`}</Text>}
              {page.not_loaded.waiting_for_glossary.length > 0 && (
                <Text size="sm">{`Waiting for glossary (not loaded yet): ${page.not_loaded.waiting_for_glossary.join(", ")}`}</Text>)}
              {(page.not_loaded.on_hold ?? []).length > 0 && (
                <Text size="sm">{`On hold: not loaded, decision pending: ${page.not_loaded.on_hold?.join(", ")}`}</Text>)}
            </div>
          )}
          {page.paused_since && <Text data-testid="product-paused" size="sm" style={{ color: "#9A3412", background: "#FFEDD5", borderRadius: 6, padding: "6px 10px" }}>
            {`Paused: not updating since ${formatWhen(page.paused_since)}`}
          </Text>}
        </div>
        {certification && <div className="product-hero-actions" data-testid="product-trust">
          <div className="product-trust">
            <CssDonut value={certification.trust_score} label="Trust score" detail="" />
            <div><strong>Trust score</strong>
              <span>{certification.flagged_rows} of {certification.rows} rows flagged · certified</span>
            </div>
          </div>
        </div>}
      </section>
      {restricted && <Alert color="var(--amz-info)" title="Access restricted" data-testid="product-route">{page.route ?? "Access has not been granted to this product."}</Alert>}
      {!restricted && !released && <div className="empty" data-testid="product-no-data">No data has been released for this product yet.</div>}
      {!restricted && released && editMissing && <Alert role="alert" color="var(--amz-info)">This saved query was not found. <a href="#/saved">Back to My saved queries</a></Alert>}
      {!restricted && released && !editMissing && (!editId || edit) && <GetData key={edit?.id ?? "new"} page={page} devUser={devUser} edit={edit} />}
      {lineage.length > 0 && <SectionCard title="Where this data comes from" className="product-lineage-card">
        <ol className="product-lineage" aria-label="Data lineage">
          {lineage.map((entry, index) => <li key={`${entry.stage}-${index}`}>
            <div className="product-lineage-node">
              <span className="product-lineage-stage">{entry.stage}</span>
              <strong>{entry.name}</strong>
              {entry.rows !== null && <span className="product-lineage-rows">{entry.rows} rows</span>}
            </div>
            {index < lineage.length - 1 && <svg className="product-lineage-arrow" width="18" height="18" viewBox="0 0 24 24"
              fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6" /></svg>}
          </li>)}
        </ol>
      </SectionCard>}
      <SectionCard title="Columns and definitions" bare actions={<span className="overview-note">{page.dictionary.length} columns</span>}>
        <DataGrid rows={page.dictionary} rowKey={(row) => row.element_key} pageSize={100}
          filters={false} sortable={false} showPagination={page.dictionary.length > 100}
          aria-label="Columns and definitions" data-testid="product-dictionary" columns={[
            { key: "column", label: "Column", value: (row) => row.label },
            { key: "name", label: "Data item", value: (row) => row.name },
            { key: "definition", label: "Definition", value: (row) => row.definition },
            { key: "type", label: "Type", value: (row) => row.data_type },
            { key: "unit", label: "Unit", value: (row) => row.unit, render: (row) => row.unit ?? "" },
          ]} emptyMessage="No columns are available." />
      </SectionCard>
    </>}
  </section>;
}
