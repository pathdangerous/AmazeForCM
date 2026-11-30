import { Title } from "@mantine/core";
import SuggestedDefects from "./SuggestedDefects";

// Phase 7.25: Govern -> Defects (plan docs/plans/phase-7.25.md). T4 puts the Suggested block here; T5 adds the list, the filters,
// the SLA and the detail.
export default function DefectsView({ devUser }: { devUser: string }) {
  return (
    <div data-testid="defects-view">
      <Title order={2} mb="xs">Defects</Title>
      <SuggestedDefects devUser={devUser} />
    </div>
  );
}
