// Phase 7.26: what each persona sees first. A persona (Olive the Operator, Eden Exceptions) has a menu of the pages it works in
// and a page it lands on; every other page is one click away under "More", still readable (read-only where the role cannot
// act) and still reachable by its address. A user who is not a persona keeps the full menu, as before.

export type NavName = "overview" | "monitoring" | "exceptions" | "onboardings" | "feeds" | "glossary" | "defects" | "status"
  | "notifications" | "reports" | "audit" | "settings" | "contacts" | "teams" | "masters" | "conflicts"
  | "gold-rules" | "external-jobs";
export type NavGroup = { label: string; items: NavName[] };

// The full menu: every page, in its groups (a user without a persona sees this one).
export const FULL_MENU: NavGroup[] = [
  { label: "Overview", items: ["overview", "monitoring"] },
  { label: "Onboard", items: ["onboardings", "feeds"] },
  { label: "Govern", items: ["glossary", "defects", "contacts", "teams"] }, // contacts: phase 7.31b; teams: 7.39
  // external-jobs: phase 7.41 (Olive's and Eden's menus do not list it, so it is under More for them)
  { label: "Operate", items: ["status", "exceptions", "external-jobs", "notifications", "settings"] },
  // phase 7.37a: the security master; 7.37b: its match conflicts; 7.37c: the gold copy rules
  { label: "Masters", items: ["masters", "conflicts", "gold-rules"] },
  { label: "Insights", items: ["reports", "audit"] },
];

const EVERY_PAGE: NavName[] = FULL_MENU.flatMap((g) => g.items);

type Persona = { landing: NavName; groups: NavGroup[] };

const PERSONAS: Record<string, Persona> = {
  "dev-operator": { // Olive: onboards a feed
    landing: "onboardings",
    groups: [
      { label: "Onboard", items: ["onboardings", "feeds"] },
      { label: "Govern", items: ["glossary", "defects", "contacts", "teams"] }, // teams: phase 7.39
      { label: "Masters", items: ["masters", "conflicts", "gold-rules"] }, // phase 7.37b: not under More; 7.37c: rules
    ],
  },
  "dev-exceptions": { // Eden: the day after
    landing: "monitoring",
    groups: [
      { label: "Overview", items: ["monitoring", "overview"] },
      { label: "Operate", items: ["exceptions"] },
      { label: "Govern", items: ["defects"] },
      { label: "Masters", items: ["masters", "conflicts", "gold-rules"] }, // phase 7.37b: not under More; 7.37c: rules
      { label: "Insights", items: ["reports", "audit"] },
    ],
  },
};

export type Menu = { groups: NavGroup[]; more: NavName[]; landing: NavName | null; persona: boolean };

export function menuFor(userId: string): Menu {
  const persona = PERSONAS[userId];
  if (!persona) return { groups: FULL_MENU, more: [], landing: null, persona: false };
  const shown = new Set(persona.groups.flatMap((g) => g.items));
  return { groups: persona.groups, more: EVERY_PAGE.filter((name) => !shown.has(name)), landing: persona.landing, persona: true };
}
