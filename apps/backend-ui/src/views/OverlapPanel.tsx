import { Button, Text } from "@mantine/core";
import { useEffect, useState } from "react";
import { getOverlap, type OverlapAnswer } from "../api";
import { formatWhen } from "../theme";

// Phase 7.23, T6: "does this data already exist?" Shown between the file's preview and "Create the feed". The API compares the
// file's columns with what existing feeds already map (code, no model) and its SHA-256 with the files already received. It
// never blocks: Create the feed stays available whatever is said here. Opening the existing product leaves the screen;
// continuing is recorded on the new onboarding's timeline when the feed is created.
export default function OverlapPanel({ uploadId, filename, sheet, headerRow, devUser, onAnswer, onContinue }: {
  uploadId: string; filename: string; sheet: string | null; headerRow: number; devUser: string;
  onAnswer: (answer: OverlapAnswer | null) => void; onContinue: () => void;
}) {
  const [answer, setAnswer] = useState<OverlapAnswer | null | undefined>(undefined); // undefined: still reading
  const [continuing, setContinuing] = useState(false);

  useEffect(() => {
    let current = true;
    setAnswer(undefined);
    setContinuing(false);
    getOverlap(uploadId, filename, devUser, { sheet, header_row: headerRow })
      .then((a) => { if (current) { setAnswer(a); onAnswer(a); } })
      .catch(() => { if (current) { setAnswer(null); onAnswer(null); } });
    return () => { current = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- onAnswer is the host's setter; the file and how it is read are the inputs
  }, [uploadId, filename, sheet, headerRow, devUser]);

  if (answer === undefined) return <Text size="sm" className="muted" role="status">Checking whether this data already exists…</Text>;
  if (answer === null) return <Text size="sm" className="muted" data-testid="overlap-failed">Whether this data already exists could not be checked. You can still create the feed.</Text>;
  if (answer.outcome !== "overlap_found") return null;

  const best = answer.feeds[0];
  return (
    <section data-testid="overlap-panel" aria-label="This data may already exist"
             style={{ border: "1px solid var(--amz-line)", borderRadius: 6, padding: "8px 12px", margin: "12px 0", maxWidth: 760 }}>
      <Text fw={600} mb={4}>This data may already exist</Text>
      {answer.same_file.length > 0 && (
        <Text size="sm" data-testid="overlap-same-file" mb={4}>
          This exact file was already received by {answer.same_file.map((s) => `${s.feed_code}${s.received_at ? ` (${formatWhen(s.received_at)})` : ""}`).join(", ")}.
        </Text>
      )}
      {answer.feeds.map((f) => (
        <div key={f.feed_id} data-testid="overlap-feed" style={{ margin: "4px 0" }}>
          <Text size="sm">
            {f.percent}% of these columns are already loaded by <code>{f.feed_code}</code>
            {f.product_name ? `, product: ${f.product_name}` : " (no product yet)"} ({f.matched_count} of {f.column_count}).
          </Text>
          <Text size="xs" className="muted">{f.matched.map((m) => `${m.column} → ${m.element_name}`).join("; ")}</Text>
        </div>
      ))}
      <div style={{ display: "flex", gap: 8, alignItems: "center", marginTop: 8, flexWrap: "wrap" }}>
        {best && <Button component="a" href={`#/feed/${best.feed_id}`} size="xs" variant="default">Open the existing product</Button>}
        <Button size="xs" aria-pressed={continuing} onClick={() => { setContinuing(true); onContinue(); }}>Continue onboarding</Button>
      </div>
      {continuing && (
        <Text size="sm" mt={4} role="status" data-testid="overlap-continuing">
          Continuing: that you saw this is recorded on the onboarding timeline when the feed is created.
        </Text>
      )}
    </section>
  );
}
