import { Text } from "@mantine/core";
import { useEffect, useState } from "react";
import { describeError, getRunTimeline, type RunTimelineT } from "../api";
import { formatWhen } from "../theme";

// Phase 7.40, T1: a load's run timeline, read when it is opened. Oldest first; each event with its time (to the second, so
// stages a second apart read apart) and its words. A load from before 7.40 says what was not recorded then.
function when(at: string): string {
  const d = new Date(at);
  return `${formatWhen(at)}:${String(d.getSeconds()).padStart(2, "0")}`;
}

export default function RunTimeline({ loadId, devUser }: { loadId: string; devUser: string }) {
  const [shown, setShown] = useState<RunTimelineT | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    getRunTimeline(loadId, devUser).then((t) => { if (live) setShown(t); })
      .catch((err: unknown) => { if (live) setError(describeError(err)); });
    return () => { live = false; };
  }, [loadId, devUser]);

  if (error) return <Text className="bad" data-testid="run-timeline-error">{error}</Text>;
  if (!shown) return <Text className="muted" data-testid="run-timeline">Reading the timeline…</Text>;
  return (
    <div data-testid="run-timeline">
      <ol style={{ margin: 0, paddingLeft: "1.2em" }}>
        {shown.events.map((e, i) => (
          <li key={i} data-testid="run-event" data-event={e.event}>
            <span className="muted" data-testid="run-event-at">{when(e.at)}</span> {e.words}
          </li>
        ))}
      </ol>
      {shown.note && <Text className="muted" size="xs" mt={4} data-testid="run-timeline-note">{shown.note}</Text>}
    </div>
  );
}
