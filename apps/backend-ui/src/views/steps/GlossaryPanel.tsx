import { Text } from "@mantine/core";
import ElementLink from "../../../../ui-shared/ElementLink";
import type { OnboardingItem } from "../../api";
import CannotMapList from "./CannotMapList";
import ItemCard, { type Choice } from "./ItemCard";
import { asList, asRecord, asText, Facts, type PanelProps } from "./shared";

function optionLabel(raw: unknown): string {
  const o = asRecord(raw);
  return o.kind === "alias" ? `Alias ${asText(o.alias)} of ${asText(o.key)}` : `New element ${asText(o.key)}`;
}

function Body({ item, devUser }: { item: OnboardingItem; devUser: string }) {
  const p = item.payload;
  if (item.kind === "mapping") {
    if (p.excluded === true) return <Text size="sm" mt="xs">Left out: not loaded.</Text>;
    return <Text size="sm" mt="xs">Mapping to <strong><ElementLink elementKey={asText(p.recommended)} devUser={devUser} /></strong></Text>;
  }
  const options = Array.isArray(p.options) ? p.options : [];
  if (p.outcome === "conflict_to_owner") {
    return <Text mt="xs">{`Clashes with: ${asList(p.clashes).join(", ")}. The glossary owner chooses one option.`}</Text>;
  }
  const option = asRecord(options[typeof p.recommended === "number" ? p.recommended : 0]);
  if (option.kind === "alias") return <Text mt="xs">{optionLabel(option)}</Text>;
  const e = asRecord(option.element);
  return (
    <Facts rows={[["Proposed new element", asText(e.key)], ["Name", asText(e.name)], ["Domain", asText(e.domain)],
                  ["Type", asText(e.data_type)], ["Unit", asText(e.unit)], ["Definition", asText(e.definition)]]} />
  );
}

// The Glossary requests step (7.31c): per cannot-map column the choice, then its element draft, then its mapping.
export default function GlossaryPanel({ ws, items, actions, devUser = "" }: PanelProps) {
  if (items.length === 0 && ws.cannot_map.length === 0) return <Text>No column needs a glossary element.</Text>;
  const cards = (list: OnboardingItem[]) => (
    <ul style={{ padding: 0, margin: 0, width: "100%" }}>
      {[...list].sort((a, b) => Number(a.kind === "mapping") - Number(b.kind === "mapping")).map((item) => {
        const conflict = item.payload.outcome === "conflict_to_owner";
        const choices: Choice[] | undefined = conflict
          ? (Array.isArray(item.payload.options) ? item.payload.options : []).map((o, i) => ({ value: i, label: optionLabel(o) }))
          : undefined;
        return <ItemCard key={item.proposal_id} item={item} actions={actions} choices={choices}><Body item={item} devUser={devUser} /></ItemCard>;
      })}
    </ul>
  );
  const listed = new Set(ws.cannot_map.map((c) => c.column));
  // a column with a mapping has left the cannot-map list: its element card and mapping card follow, still together
  const rest = [...new Set(items.map((item) => item.column))].filter((column) => !listed.has(column ?? ""));
  return (
    <div>
      <CannotMapList columns={ws.cannot_map} actions={actions}
                     below={(column) => cards(items.filter((item) => item.column === column))} />
      {rest.map((column) => <div key={column ?? ""}>{cards(items.filter((item) => item.column === column))}</div>)}
    </div>
  );
}
