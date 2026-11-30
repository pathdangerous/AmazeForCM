import { Group, Title } from "@mantine/core";
import { useState } from "react";
import DefectDetail from "./DefectDetail";
import DefectsList from "./DefectsList";
import RaiseDefect from "./RaiseDefect";
import SuggestedDefects from "./SuggestedDefects";

// Phase 7.25: Govern -> Defects (plan docs/plans/phase-7.25.md). Every data defect, recorded once, with its evidence, owner,
// assignee and lifecycle: the list with its filters, chips and SLA; New defect (by hand); the Suggested block (found by code); and,
// at #/defects/<id>, one defect with its timeline and the moves the database allows.
export default function DefectsView({ devUser, people, defectId, roles = [] }: {
  devUser: string; people: Record<string, string>; defectId: string | null; roles?: string[];
}) {
  const [refresh, setRefresh] = useState(0); // bumped when a defect is raised, so the list reads again
  if (defectId) return <DefectDetail id={defectId} devUser={devUser} people={people} roles={roles} />;
  return (
    <div data-testid="defects-view">
      <Group justify="space-between" align="start" mb="xs">
        <Title order={2}>Defects</Title>
        <RaiseDefect label="New defect" devUser={devUser} source={{ kind: "manual", ref: null, title: "" }}
                     onRaised={() => setRefresh((n) => n + 1)} />
      </Group>
      <DefectsList devUser={devUser} people={people} refresh={refresh} />
      <SuggestedDefects devUser={devUser} onRaised={() => setRefresh((n) => n + 1)} />
    </div>
  );
}
