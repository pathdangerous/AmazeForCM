import { Text } from "@mantine/core";
import { useCallback, useEffect, useState } from "react";
import { apiGet, type FeedScheduleT, type User, type Workspace } from "../../api";
import DependenciesPanel from "../DependenciesPanel";
import FilePatternPanel from "../FilePatternPanel";
import MasterSourcePanel from "../MasterSourcePanel";
import ScheduleSection from "../ScheduleSection";
import SlaPanel from "../SlaPanel";
import StakeholdersPanel from "../StakeholdersPanel";

// Phase 7.31b, T3: the onboarding's "Schedule & SLA" step (plan docs/plans/phase-7.31b.md, assumptions 10 to 14). The feed
// page's own panels, on the same endpoints and tables: nothing is stored twice. Only the schedule is needed to go on; the
// line at the top says what is not set yet (the API's list). Each save asks the workspace to read again.
type ScheduleView = { current: FeedScheduleT | null; versions: FeedScheduleT[] };

export default function SchedulePanel({ ws, me, devUser, people, onChanged }: {
  ws: Workspace; me: User | null; devUser: string; people: Record<string, string>; onChanged: () => void;
}) {
  const feedId = ws.session.feed_id;
  const [schedule, setSchedule] = useState<ScheduleView | null>(null);
  const [reads, setReads] = useState(0);
  const notSet = ws.inputs?.not_set ?? [];

  useEffect(() => {
    let live = true;
    apiGet<ScheduleView>(`/api/amaze/feeds/${feedId}/schedule`, devUser)
      .then((s) => { if (live) setSchedule(s); })
      .catch(() => { if (live) setSchedule({ current: null, versions: [] }); });
    return () => { live = false; };
  }, [feedId, devUser, reads]);

  const changed = useCallback(() => { setReads((n) => n + 1); onChanged(); }, [onChanged]);

  return (
    <div data-testid="schedule-step">
      <Text data-testid="schedule-step-not-set" mb="sm">
        {notSet.length ? `Not set yet: ${notSet.join(", ")}. Only the schedule is needed to go on.` : "Everything in this step is set."}
      </Text>
      <h3 style={{ margin: "8px 0 4px" }}>Schedule</h3>
      {schedule && (
        <ScheduleSection feedId={feedId} schedule={schedule.current} schedules={schedule.versions} me={me} devUser={devUser}
                         onChanged={changed} people={people} />
      )}
      <SlaPanel feedId={feedId} me={me} devUser={devUser} people={people} scheduleKind={schedule?.current?.kind ?? null}
                onSaved={changed} />
      <DependenciesPanel feedId={feedId} me={me} devUser={devUser} onSaved={changed} />
      <FilePatternPanel feedId={feedId} me={me} devUser={devUser} onSaved={changed} />
      <MasterSourcePanel feedId={feedId} me={me} devUser={devUser} onSaved={changed} />
      <StakeholdersPanel feedId={feedId} me={me} devUser={devUser} people={people} onSaved={changed} />
    </div>
  );
}
