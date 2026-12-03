import { Anchor, Text } from "@mantine/core";
import { useState } from "react";
import { describeError, getMappingSamples, type MappingSamplesAnswer } from "../api";

// Phase 7.30: two records drawn at random from the feed's latest file, under a mapping. Read only; every click draws again.
const words = (value: string | null) => (value === null || value === "" ? "(empty)" : value);

export default function SampleRecords({ feedId, column, devUser }: { feedId: string; column: string; devUser: string }) {
  const [answer, setAnswer] = useState<MappingSamplesAnswer | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const show = async () => {
    setBusy(true);
    setFailure(null);
    try {
      setAnswer(await getMappingSamples(feedId, column, devUser));
    } catch (err: unknown) {
      setFailure(describeError(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <Anchor component="button" type="button" role="link" size="xs" disabled={busy} onClick={show}>Show 2 sample records</Anchor>
      {failure && <Text size="xs" role="alert">{failure}</Text>}
      {answer && (
        <div data-testid="samples">
          {answer.outcome === "no_file" && <Text size="xs">{answer.reason}</Text>}
          {answer.outcome === "column_not_found" && <Text size="xs">{`The latest file has no column ${answer.column}.`}</Text>}
          {answer.outcome === "samples_shown" && answer.samples.map((s) => (
            <Text size="xs" key={s.row} mt={4}>
              <strong>{`row ${s.row} of ${answer.row_count}`}</strong>: <code>{words(s.value)}</code>
              {s.others.length > 0 && <span className="muted">{` · ${s.others.map((o) => `${o.column} ${words(o.value)}`).join(" · ")}`}</span>}
            </Text>
          ))}
        </div>
      )}
    </div>
  );
}
