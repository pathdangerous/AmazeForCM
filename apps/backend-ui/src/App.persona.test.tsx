import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "./App";
import { renderWithTheme, shellRoutes, stubFetch, USERS } from "./test/fixtures";
import { FULL_MENU, menuFor } from "./navigation";

// Phase 7.26: each persona lands on its own page and sees its own menu first; every other page is under "More".

const OLIVE = { id: "dev-operator", display_name: "Olive Operator", email: "o@example.test",
  roles: ["backend_team", "data_owner", "data_steward", "checker", "glossary_owner"], app: "backend" };
const EDEN = { id: "dev-exceptions", display_name: "Eden Exceptions", email: "e@example.test", roles: ["exception_manager", "operations"],
  app: "backend" };
const RILEY = { id: "dev-requester", display_name: "Riley Requester", email: "r@example.test", roles: ["requester"], app: "consumer" };
const EVERYONE = [OLIVE, EDEN, RILEY, ...USERS];

beforeEach(() => { window.location.hash = ""; localStorage.clear(); });
afterEach(() => {
  cleanup();
  localStorage.clear();
  window.location.hash = "";
  vi.unstubAllGlobals();
});

// The shell with /api/me answering for whoever the X-Dev-User header names; the pages' own data is not stubbed (they show an error).
function shell(fourEyes: boolean) {
  const stub = stubFetch({ ...shellRoutes(), "GET /api/dev/users": EVERYONE, "GET /api/health": { four_eyes: fourEyes } });
  const base = globalThis.fetch;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    if (url.endsWith("/api/me")) {
      const id = (init?.headers as Record<string, string> | undefined)?.["X-Dev-User"];
      return new Response(JSON.stringify(EVERYONE.find((u) => u.id === id) ?? USERS[0]), { status: 200,
        headers: { "Content-Type": "application/json" } });
    }
    return base(input, init);
  }));
  return stub;
}

async function nav() {
  return await screen.findByRole("navigation", { name: "Main" });
}
const groups = (n: HTMLElement) => [...n.querySelectorAll(".nav-group-label")].map((label) => [label.textContent,
  [...label.parentElement!.querySelectorAll("a")].map((a) => a.textContent)]);
const pick = async (id: string) => {
  const select = await screen.findByTestId("dev-user");
  await waitFor(() => expect(within(select).getAllByRole("option").some((o) => (o as HTMLOptionElement).value === id)).toBe(true));
  fireEvent.change(select, { target: { value: id } });
};

test("a menu is defined for each persona and every page is in it or under More; anyone else has the full menu", () => {
  const every = FULL_MENU.flatMap((g) => g.items).sort();
  for (const id of ["dev-operator", "dev-exceptions"]) {
    const m = menuFor(id);
    expect([...m.groups.flatMap((g) => g.items), ...m.more].sort()).toEqual(every);
    expect(m.groups.flatMap((g) => g.items).filter((n) => m.more.includes(n))).toEqual([]);
  }
  expect(menuFor("dev-data-steward")).toEqual({ groups: FULL_MENU, more: [], landing: null, persona: false });
  expect(menuFor("dev-operator").landing).toBe("onboardings");
  expect(menuFor("dev-exceptions").landing).toBe("monitoring");
});

test("Olive lands on Onboardings and sees Onboard and Govern (Glossary, Defects, Contacts) first, the rest under More", async () => {
  shell(false);
  renderWithTheme(<App />);
  const n = await nav();
  await waitFor(() => expect(window.location.hash).toBe("#/onboardings"));
  // phase 7.31b: Contacts, under Govern
  // phase 7.37b: the Masters group, not under More; phase 7.39: Teams, under Govern
  expect(groups(n)).toEqual([["Onboard", ["Onboardings", "Feeds"]], ["Govern", ["Glossary", "Defects", "Contacts", "Teams"]],
    ["Masters", ["Security master", "Match conflicts", "Gold copy rules"]]]); // 7.37c: Gold copy rules
  expect(within(n).queryByRole("link", { name: "Monitoring" })).toBeNull();
  expect(within(n).queryByRole("link", { name: "Exception manager" })).toBeNull();
  const more = within(n).getByTestId("nav-more");
  expect(more.getAttribute("aria-expanded")).toBe("false");
  fireEvent.click(more);
  expect(more.getAttribute("aria-expanded")).toBe("true");
  expect(within(n).getByTestId("nav-more-items").textContent).toContain("Monitoring");
  expect(within(n).getByRole("link", { name: "Exception manager" }).getAttribute("href")).toBe("#/exceptions");
});

test("Eden lands on Monitoring and sees Overview, Operate, Govern and Insights first", async () => {
  shell(false);
  localStorage.setItem("amaze.devUser", "dev-exceptions");
  renderWithTheme(<App />);
  const n = await nav();
  await waitFor(() => expect(window.location.hash).toBe("#/monitoring"));
  expect(groups(n)).toEqual([["Overview", ["Monitoring", "Operations overview"]], ["Operate", ["Exception manager"]],
    ["Govern", ["Defects"]], ["Masters", ["Security master", "Match conflicts", "Gold copy rules"]],
    ["Insights", ["Reports", "Audit"]]]);
  // phase 7.37b: the Masters group, not under More
  expect(within(n).queryByRole("link", { name: "Onboardings" })).toBeNull();
  fireEvent.click(within(n).getByTestId("nav-more"));
  expect(within(n).getByTestId("nav-more-items").textContent).toContain("Onboardings");
});

test("the persona's name and one line about its job are at the top of the menu, with four-eyes on or off", async () => {
  for (const fourEyes of [false, true]) {
    shell(fourEyes);
    localStorage.setItem("amaze.devUser", "dev-exceptions");
    renderWithTheme(<App />);
    const top = await screen.findByTestId("menu-persona");
    await waitFor(() => expect(top.textContent).toContain("Eden Exceptions"));
    expect(top.textContent).toContain("Exceptions: runs the day after");
    expect(top.parentElement?.firstElementChild).toBe(top); // the first thing in the menu
    cleanup();
    window.location.hash = "";
  }
});

test("a deep link to a page under More still opens it, and the menu shows where the person is", async () => {
  shell(false);
  localStorage.setItem("amaze.devUser", "dev-exceptions");
  window.location.hash = "#/glossary";
  renderWithTheme(<App />);
  const n = await nav();
  await waitFor(() => expect(within(n).getByRole("link", { name: "Glossary" }).getAttribute("aria-current")).toBe("page"));
  expect(window.location.hash).toBe("#/glossary"); // a deep link is never replaced by the landing
  expect(within(n).getByTestId("nav-more").getAttribute("aria-expanded")).toBe("true");
  expect(await screen.findByRole("heading", { name: "Glossary" })).toBeTruthy();
});

test("a user without a persona keeps the full menu, no More, no persona line, and no landing page of their own", async () => {
  shell(true); // Blake (the first backend user of the stub) is no persona
  localStorage.setItem("amaze.devUser", "dev-backend-team");
  renderWithTheme(<App />);
  const n = await nav();
  await waitFor(() => expect(within(n).getByRole("link", { name: "Monitoring" })).toBeTruthy());
  expect(groups(n).map(([label]) => label)).toEqual(["Overview", "Onboard", "Govern", "Operate", "Masters", "Insights"]);
  expect(within(n).queryByTestId("nav-more")).toBeNull();
  expect(screen.queryByTestId("menu-persona")).toBeNull();
  expect(window.location.hash).toBe("");
});

test("switching person from the previous person's landing page lands on the new one's, and from a deep page stays put", async () => {
  shell(false);
  renderWithTheme(<App />);
  await waitFor(() => expect(window.location.hash).toBe("#/onboardings"));
  await pick("dev-exceptions");
  await waitFor(() => expect(window.location.hash).toBe("#/monitoring"));
  window.location.hash = `#/feed/00000000-0000-4000-8000-0000000000f1`; // somewhere particular
  await pick("dev-operator");
  await screen.findByText("Olive Operator", { selector: "strong" });
  expect(window.location.hash).toBe("#/feed/00000000-0000-4000-8000-0000000000f1");
});
