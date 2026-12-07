import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { navigation } from "../../ui-shared/devPersona";
import { afterEach, expect, test, vi } from "vitest";
import App from "./App";
import { renderWithTheme, shellRoutes, stubFetch } from "./test/fixtures";

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

test("the dev-user select lists the stubbed users", async () => {
  stubFetch(shellRoutes());
  renderWithTheme(<App />);
  // 7.37b: the file's first render pays for loading the whole App while the suite runs in parallel; the default 1 s wait
  // was missed now and then (1027 ms), so the first render gets 5 s. What is checked is unchanged.
  const select = await screen.findByTestId("dev-user", undefined, { timeout: 5_000 });
  expect(select.tagName).toBe("SELECT"); // a native select: the story's selectOption needs it (plan, 10.3)
  await within(select).findByText("Blake Backend (backend_team)", undefined, { timeout: 5_000 });
  expect(within(select).getByText("Sam Steward (data_steward)")).toBeTruthy();
  const who = await screen.findByTestId("signed-in-as");
  expect(who).toHaveProperty("textContent", "Blake Backend"); // the name only, no "Signed in as" text
  expect(who.getAttribute("aria-label")).toBe("Signed in user");
});

const PERSONAS = [
  { id: "dev-requester", display_name: "Requester", roles: ["requester"], app: "consumer" },
  { id: "dev-exceptions", display_name: "Eden Exceptions", roles: ["exception_manager", "operations"], app: "backend" },
  { id: "dev-data-steward", display_name: "Steward", roles: ["data_steward"], app: "backend" },
  { id: "dev-operator", display_name: "Operator", roles: ["backend_team"], app: "backend" },
];

test("four-eyes on lists every user, Eden Exceptions included, with the first role in brackets", async () => {
  stubFetch({ ...shellRoutes(), "GET /api/dev/users": PERSONAS, "GET /api/health": { four_eyes: true } });
  renderWithTheme(<App />);
  const select = await screen.findByTestId("dev-user");
  await within(select).findByText("Eden Exceptions (exception_manager)");
  expect(within(select).getAllByRole("option").map(o => (o as HTMLOptionElement).value))
    .toEqual(["dev-requester", "dev-exceptions", "dev-data-steward", "dev-operator"]);
});

test("four-eyes off exposes exactly Operator, Exceptions and User, each with its line", async () => {
  const users = PERSONAS;
  stubFetch({ ...shellRoutes(), "GET /api/dev/users": users, "GET /api/health": { four_eyes: false } });
  renderWithTheme(<App />);
  const select = await screen.findByTestId("dev-user");
  await within(select).findByText("Operator");
  expect(within(select).getAllByRole("option").map(o => (o as HTMLOptionElement).value))
    .toEqual(["dev-operator", "dev-exceptions", "dev-requester"]);
  fireEvent.change(select, { target: { value: "dev-exceptions" } }); // each persona's menu and line: App.persona.test.tsx
  expect(localStorage.getItem("amaze.devUser")).toBe("dev-exceptions");
  const assign = vi.spyOn(navigation, "assign").mockImplementation(() => {});
  fireEvent.change(select, { target: { value: "dev-requester" } });
  expect(assign).toHaveBeenCalledWith("/market/");
  expect(localStorage.getItem("amaze.devUser")).toBe("dev-requester");
});

test("phase 7.24: Monitoring is under Overview, the Exception manager under Operate, and each route opens its page", async () => {
  stubFetch({ ...shellRoutes(), "GET /api/amaze/monitoring": { outcome: "no_registered_feeds" },
    "GET /api/amaze/exceptions?page=1": { outcome: "no_exceptions", reason: "no_held_load_has_exceptions",
      counts: { by_status: {}, by_feed: [], by_rule: [] } } });
  window.location.hash = "#/monitoring";
  renderWithTheme(<App />);
  const nav = await screen.findByRole("navigation", { name: "Main" });
  const groupOf = (name: string) => within(nav).getByRole("link", { name }).parentElement!.querySelector(".nav-group-label")!.textContent;
  expect(groupOf("Monitoring")).toBe("Overview");
  expect(groupOf("Exception manager")).toBe("Operate");
  expect(await screen.findByRole("heading", { name: "Monitoring" })).toBeTruthy();
  expect(within(nav).getByRole("link", { name: "Monitoring" }).getAttribute("aria-current")).toBe("page");
  window.location.hash = "#/exceptions";
  expect(await screen.findByRole("heading", { name: "Exception manager" })).toBeTruthy();
  expect(within(nav).getByRole("link", { name: "Exception manager" }).getAttribute("aria-current")).toBe("page");
  window.location.hash = "";
});
