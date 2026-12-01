// Times on the consumer pages are UTC (phase 7.27, plan assumption 16). theme.ts's formatWhen() prints the browser's local time,
// and theme.ts is byte-identical in both apps, so the UTC helpers live here.

const HAS_ZONE = /(?:Z|[+-]\d{2}:?\d{2})$/;

export function formatUtc(value: string): string {
  const at = new Date(HAS_ZONE.test(value) ? value : `${value.replace(/\.\d+$/, "")}Z`); // no zone given: UTC, not local
  if (Number.isNaN(at.getTime())) return value;
  return `${at.toISOString().slice(0, 10)} ${at.toISOString().slice(11, 16)} UTC`;
}

// "Updated daily, last released 2026-12-01 07:12 UTC"; a one-time load says "released"; nothing released says so.
export function freshnessLine(frequency: string | null | undefined, releasedAt: string | null | undefined): string {
  if (!releasedAt) return "Not released yet";
  const when = formatUtc(releasedAt);
  if (!frequency) return `Last released ${when}`;
  return `${frequency}, ${frequency === "One-time load" ? "released" : "last released"} ${when}`;
}
