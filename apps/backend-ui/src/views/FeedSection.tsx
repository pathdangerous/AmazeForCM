import { Anchor, Button, Group, Text, Title } from "@mantine/core";
import {
  createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode,
} from "react";

// Phase 7.28: one collapsible section for the feed page (and the Deliveries tab), the index ("On this page") that lists
// the sections rendered now, "Back to index", and the "!" for a decision waiting on the current user. Backend UI only.
//
// A section is a native <details>; collapsing hides its content and keeps it mounted, so state and half-made choices
// survive. Open or closed is remembered per feed in localStorage (every read and write in try/catch: when storage fails
// everything starts open and works for this visit). A section that is not rendered is not in the index: each one
// registers itself when it mounts and leaves when it unmounts. A section's "!" is reported to the page by the section
// that knows (useReportAttention); the page never works it out again.

const storageKey = (feedId: string) => `amaze.feed.${feedId}.collapsed`;

function readCollapsed(feedId: string): Record<string, boolean> {
  try {
    const raw = localStorage.getItem(storageKey(feedId));
    const parsed: unknown = raw ? JSON.parse(raw) : {};
    if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) return {};
    return Object.fromEntries(Object.entries(parsed).filter(([, v]) => v === true));
  } catch {
    return {};
  }
}

// Merges into what is stored, so the Overview and the Deliveries tab (two groups, one key) never overwrite each other.
function writeCollapsed(feedId: string, patch: Record<string, boolean>): void {
  try {
    const next = { ...readCollapsed(feedId), ...patch };
    for (const name of Object.keys(next)) if (!next[name]) delete next[name];
    localStorage.setItem(storageKey(feedId), JSON.stringify(next));
  } catch {
    // storage blocked: the choice holds until the page is left
  }
}

export type SectionEntry = { name: string; title: string; el: HTMLElement; heading: HTMLElement | null };

export type SectionGroupState = {
  collapsed: Record<string, boolean>;
  entries: Record<string, SectionEntry>;
  reported: Record<string, boolean>;
  setOpen: (name: string, open: boolean) => void;
  setAll: (open: boolean) => void;
  register: (entry: SectionEntry) => void;
  unregister: (entry: SectionEntry) => void;
  setAttention: (name: string, needed: boolean) => void;
  anyAttention: (own?: Record<string, boolean>) => boolean;
};

export function useSectionGroup(feedId: string): SectionGroupState {
  const [collapsed, setCollapsed] = useState(() => readCollapsed(feedId));
  const [entries, setEntries] = useState<Record<string, SectionEntry>>({});
  const [reported, setReported] = useState<Record<string, boolean>>({});
  const names = useRef<string[]>([]);
  names.current = Object.keys(entries);

  const setOpen = useCallback((name: string, open: boolean) => {
    setCollapsed((prev) => {
      if (!!prev[name] === !open) return prev;
      const next = { ...prev };
      if (open) delete next[name]; else next[name] = true;
      return next;
    });
    writeCollapsed(feedId, { [name]: !open });
  }, [feedId]);
  const setAll = useCallback((open: boolean) => {
    const patch = Object.fromEntries(names.current.map((n) => [n, !open]));
    setCollapsed((prev) => {
      const next = { ...prev };
      for (const n of names.current) if (open) delete next[n]; else next[n] = true;
      return next;
    });
    writeCollapsed(feedId, patch);
  }, [feedId]);
  const register = useCallback((entry: SectionEntry) => setEntries((prev) => ({ ...prev, [entry.name]: entry })), []);
  const unregister = useCallback((entry: SectionEntry) => setEntries((prev) => {
    if (prev[entry.name] !== entry) return prev;
    const next = { ...prev };
    delete next[entry.name];
    return next;
  }), []);
  const setAttention = useCallback((name: string, needed: boolean) =>
    setReported((prev) => (!!prev[name] === needed ? prev : { ...prev, [name]: needed })), []);
  const anyAttention = useCallback((own: Record<string, boolean> = {}) =>
    Object.values({ ...reported, ...own }).some(Boolean), [reported]);

  return useMemo(() => ({ collapsed, entries, reported, setOpen, setAll, register, unregister, setAttention, anyAttention }),
    [collapsed, entries, reported, setOpen, setAll, register, unregister, setAttention, anyAttention]);
}

// A section reports "a decision waits for the current user, and they can take it now" to the page. It does so when the
// answer changes, and says false when it leaves the page.
export function useReportAttention(report: ((needed: boolean) => void) | undefined, needed: boolean): void {
  const latest = useRef(report);
  latest.current = report;
  useEffect(() => { latest.current?.(needed); }, [needed]);
  useEffect(() => () => latest.current?.(false), []);
}

// Who waits for the current user: the next step of a proposal is a role they hold, and (four-eyes on) they have not
// decided an earlier step of the same proposal themselves.
export function waitsForUser(
  p: { status: string; required_approver_roles: string[]; decisions: { decided_by: string }[] },
  roles: string[], userId: string, fourEyes: boolean,
): boolean {
  if (p.status !== "pending") return false;
  const role = p.required_approver_roles[p.decisions.length];
  if (!role || !roles.includes(role)) return false;
  return !(fourEyes && p.decisions.some((d) => d.decided_by === userId));
}

// The "!": a fill (the warning fill and its contrast partner), never coloured text.
export function AttentionBadge({ testId }: { testId: string }) {
  return (
    <span role="img" aria-label="Action needed" data-testid={testId}
          style={{ display: "inline-flex", alignItems: "center", justifyContent: "center", minWidth: 18, height: 18, padding: "0 5px",
                   marginLeft: 6, borderRadius: 9, fontSize: 12, fontWeight: 700, lineHeight: 1, verticalAlign: "middle",
                   background: "var(--amz-warning)", color: "var(--amz-on-bright)", border: "1px solid var(--amz-on-bright)" }}>
      !
    </span>
  );
}

type GroupContext = {
  isOpen: (name: string) => boolean;
  setOpen: (name: string, open: boolean) => void;
  register: (entry: SectionEntry) => void;
  unregister: (entry: SectionEntry) => void;
  needed: (name: string) => boolean;
};
const Ctx = createContext<GroupContext | null>(null);

// The index, Collapse all / Expand all and Back to index, around the sections of one tab. `own` holds the "!" of the
// sections the page itself draws; `active` is false while the tab is not the one shown (no Back to index then).
export function SectionGroup({ group, indexId, active = true, own = {}, children }: {
  group: SectionGroupState; indexId: string; active?: boolean; own?: Record<string, boolean>; children: ReactNode;
}) {
  const { collapsed, entries, reported, setOpen, setAll, register, unregister } = group;
  const navRef = useRef<HTMLElement>(null);
  const [past, setPast] = useState(false);
  const needed = useCallback((name: string) => !!(own[name] || reported[name]), [own, reported]);
  const value = useMemo<GroupContext>(() => ({
    isOpen: (name) => !collapsed[name], setOpen, register, unregister, needed,
  }), [collapsed, setOpen, register, unregister, needed]);

  const listed = Object.values(entries).sort((a, b) =>
    a.el === b.el ? 0 : a.el.compareDocumentPosition(b.el) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1);
  const hasIndex = listed.length > 0;

  useEffect(() => {
    if (!active || !hasIndex) { setPast(false); return; }
    const check = () => setPast((navRef.current?.getBoundingClientRect().bottom ?? 0) < 0);
    check();
    window.addEventListener("scroll", check, true); // true: a scrolling panel inside the page does not bubble
    window.addEventListener("resize", check);
    return () => {
      window.removeEventListener("scroll", check, true);
      window.removeEventListener("resize", check);
    };
  }, [active, hasIndex]);

  const go = (e: SectionEntry) => {
    setOpen(e.name, true);
    e.el.scrollIntoView?.({ block: "start" });
    e.heading?.focus({ preventScroll: true });
  };
  const back = () => {
    navRef.current?.scrollIntoView?.({ block: "start" });
    navRef.current?.querySelector<HTMLElement>("[data-index-link]")?.focus({ preventScroll: true });
  };

  return (
    <Ctx.Provider value={value}>
      {hasIndex && (
        <nav ref={navRef} data-testid={indexId} aria-label="On this page"
             style={{ margin: "8px 0", padding: "8px 12px", border: "1px solid var(--amz-line)", background: "var(--amz-panel)" }}>
          <Group justify="space-between" align="flex-start" gap="sm">
            <div>
              <Text fw={700} size="sm">On this page</Text>
              <ul style={{ listStyle: "none", display: "flex", flexWrap: "wrap", gap: "4px 16px", margin: "4px 0 0", padding: 0 }}>
                {listed.map((e) => (
                  <li key={e.name}>
                    <Anchor component="button" type="button" size="sm" data-index-link="" data-testid={`index-${e.name}`}
                            onClick={() => go(e)}>
                      {e.title}
                      {needed(e.name) && <AttentionBadge testId={`attention-${e.name}`} />}
                    </Anchor>
                  </li>
                ))}
              </ul>
            </div>
            <Group gap="xs">
              <Button size="compact-xs" variant="default" onClick={() => setAll(false)}>Collapse all</Button>
              <Button size="compact-xs" variant="default" onClick={() => setAll(true)}>Expand all</Button>
            </Group>
          </Group>
        </nav>
      )}
      {children}
      {active && past && (
        <Button data-testid="back-to-index" onClick={back} size="sm"
                style={{ position: "fixed", right: 16, bottom: 16, zIndex: 50 }}>
          Back to index
        </Button>
      )}
    </Ctx.Provider>
  );
}

// One part of a page: section-<name> with its heading in a <summary>. Without a SectionGroup around it (a section shown on
// its own) it is the same, open at first, and nothing is remembered.
export default function FeedSection({ name, title, level = 3, children }: {
  name: string; title: string; level?: 3 | 4; children: ReactNode;
}) {
  const group = useContext(Ctx);
  const [localOpen, setLocalOpen] = useState(true);
  const rootRef = useRef<HTMLDivElement>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const register = group?.register;
  const unregister = group?.unregister;

  useLayoutEffect(() => {
    if (!register || !unregister || !rootRef.current) return;
    const entry: SectionEntry = { name, title, el: rootRef.current, heading: headingRef.current };
    register(entry);
    return () => unregister(entry);
  }, [register, unregister, name, title]);

  const open = group ? group.isOpen(name) : localOpen;
  const toggle = (e: { preventDefault: () => void }) => {
    e.preventDefault(); // the open state is ours, not the browser's
    if (group) group.setOpen(name, !open); else setLocalOpen(!open);
  };

  return (
    <div data-testid={`section-${name}`} ref={rootRef}>
      <details open={open}>
        <summary onClick={toggle}
                 style={{ display: "flex", alignItems: "center", gap: 8, cursor: "pointer", listStyle: "none",
                          marginTop: level === 3 ? "var(--mantine-spacing-xl)" : "var(--mantine-spacing-md)",
                          marginBottom: "var(--mantine-spacing-xs)" }}>
          <span aria-hidden="true" style={{ width: 12, flex: "none" }}>{open ? "▾" : "▸"}</span>
          <Title order={level} m={0} tabIndex={-1} ref={headingRef}>{title}</Title>
          {group?.needed(name) && <AttentionBadge testId={`summary-attention-${name}`} />}
        </summary>
        <div>{children}</div>
      </details>
    </div>
  );
}
