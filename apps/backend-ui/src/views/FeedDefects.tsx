import { Group, Text } from "@mantine/core";
import { useState } from "react";
import DefectsList from "./DefectsList";
import RaiseDefect from "./RaiseDefect";

// Phase 7.25, T6: a feed page's Defects tab (#/feed/<id>/defects): the defects of this feed, and New defect with the feed filled in.
export default function FeedDefects({ feedId, feedCode, devUser, people }: {
  feedId: string; feedCode: string; devUser: string; people: Record<string, string>;
}) {
  const [refresh, setRefresh] = useState(0);
  return (
    <div data-testid="feed-defects">
      <Group justify="space-between" align="start" my="xs">
        <Text size="sm" className="muted">Every data defect recorded for {feedCode}, with its owner, assignee and where it stands.</Text>
        <RaiseDefect label="New defect for this feed" devUser={devUser} onRaised={() => setRefresh((n) => n + 1)}
                     source={{ kind: "manual", ref: null, title: "", feed: feedCode }} />
      </Group>
      <DefectsList devUser={devUser} people={people} feedId={feedId} refresh={refresh} />
    </div>
  );
}
