import type { OnCallItemT } from "../api";
import { formatWhen } from "../theme";

// Phase 7.40, T3: inside a Monitoring row's Status cell, one block per open breach, held load or dependency wait: what
// happened, what it affects, whom to call now, what to do next, and when the next level goes and to whom. Nothing open:
// nothing drawn (the row is as before).
const provider = (side: string | null | undefined) => (side === "sender" ? " (provider side)" : "");

function nextLine(i: OnCallItemT): string {
  const n = i.next_level;
  if (!n) return i.no_next ?? "";
  const to = n.teams.join(", ") || "no team";
  return n.at ? `Next: level ${n.level}${provider(n.side)} at ${formatWhen(n.at)} to ${to}.`
    : `Next: level ${n.level}${provider(n.side)} to ${to}, when the SLA check opens the breach.`;
}

export default function OnCallPanel({ items }: { items: OnCallItemT[] }) {
  if (items.length === 0) return null;
  return (
    <div data-testid="on-call" style={{ marginTop: 6, fontSize: 12, borderLeft: "3px solid var(--amz-line)", paddingLeft: 6 }}>
      {items.map((i, n) => (
        <div key={`${i.event}-${i.breach_id ?? i.load_id ?? n}`} data-testid="on-call-item" data-event={i.event}
             style={{ marginTop: n > 0 ? 6 : 0 }}>
          <div data-testid="on-call-event"><strong>{i.event_name}{i.level !== null ? `, level ${i.level}${provider(i.side)}` : ""}</strong>
            <span className="muted"> since {formatWhen(i.since)}</span></div>
          {i.level !== null && <div data-testid="on-call-impact">Impact: {i.impact ?? "not stated"}</div>}
          <div data-testid="on-call-team">{i.teams.length === 0 ? (i.no_team ?? "") : "Call now: " + i.teams.map((t) =>
            `${t.name}, on call ${t.on_call ?? "not set"}, ${t.group_email ?? "no group email"}`).join("; ")}</div>
          <div data-testid="on-call-next-step">Next step: {i.next_step}</div>
          <div data-testid="on-call-next-level" className="muted">{nextLine(i)}</div>
        </div>
      ))}
    </div>
  );
}
