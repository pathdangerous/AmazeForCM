import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { User } from "../api";
import { menuFor } from "../navigation";
import { formatWhen } from "../theme";
import { renderWithTheme, Reply, stubFetch, USERS } from "../test/fixtures";
import ExternalJobsView from "./ExternalJobsView";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
Element.prototype.scrollIntoView = vi.fn(); // jsdom has none; the Select's search scrolls to its first option

// Phase 7.41, T4: Operate -> External jobs (plan docs/plans/phase-7.41.md, assumption 13). The jobs Amaze does not run that a
// feed may wait for. Every backend role reads; the backend team adds and edits (a new version; the code is fixed). The owner
// team is a Mantine Select (CLAUDE.md's exception). Each job shows its last 7 reports.
const URL = "/api/amaze/external-jobs";
const OLIVE: User = { id: "dev-operator", display_name: "Olive Operator", email: "o@example.test", app: "backend",
                      roles: ["backend_team", "data_owner"] };
const STEWARD = USERS.find((u) => u.roles.includes("data_steward"))!;
const OPS = { team_id: "00000000-0000-4000-8000-0000000000e1", name: "Upstream ops" };
const L2 = { team_id: "00000000-0000-4000-8000-0000000000e2", name: "IT Operations L2" };
const EOD = { id: "j1v1", job_id: "00000000-0000-4000-8000-0000000000f1", code: "UPSTREAM_EOD", version: 1,
              name: "Upstream end of day", owner_team_id: OPS.team_id, description: "The upstream batch",
              created_at: "2026-12-10T08:00:00Z", decided_by: "dev-operator" };
const run = (n: number, outcome: "finished" | "failed") => ({
  id: `r${n}`, job_id: EOD.job_id, business_date: `2026-12-${String(14 - n).padStart(2, "0")}`, outcome,
  reported_at: `2026-12-${String(14 - n).padStart(2, "0")}T07:1${n % 10}:00Z`, detail: null, created_at: "2026-12-14T07:00:00Z" });
const REPORTS = [run(0, "finished"), run(1, "failed"), run(2, "finished"), run(3, "finished"), run(4, "finished"),
                 run(5, "finished"), run(6, "finished")];
const QUIET = { ...EOD, id: "j2v1", job_id: "00000000-0000-4000-8000-0000000000f2", code: "RISK_CALC", name: "Risk calc",
                owner_team_id: L2.team_id, description: null };
const LISTED = { outcome: "external_jobs_listed", teams: [L2, OPS],
                 jobs: [{ job: QUIET, owner_team: L2.name, last_reports: [] },
                        { job: EOD, owner_team: OPS.name, last_reports: REPORTS }] };

test("the list shows each job's code, name, owner team and its last 7 reports", async () => {
  stubFetch({ [`GET ${URL}`]: LISTED });
  renderWithTheme(<ExternalJobsView devUser={STEWARD.id} me={STEWARD} />, { env: "test" });
  const eod = await screen.findByTestId("external-job-row-UPSTREAM_EOD");
  expect(eod.textContent).toContain("Upstream end of day");
  expect(eod.textContent).toContain("Upstream ops");
  const reports = screen.getAllByTestId("external-job-report-UPSTREAM_EOD");
  expect(reports).toHaveLength(7);
  expect(reports[0].textContent).toBe(`2026-12-14 finished at ${formatWhen(REPORTS[0].reported_at)}`);
  expect(reports[1].textContent).toBe(`2026-12-13 failed at ${formatWhen(REPORTS[1].reported_at)}`);
  expect(screen.getByTestId("external-job-row-RISK_CALC").textContent).toContain("No report yet");
  expect(screen.queryByTestId("external-job-add")).toBeNull(); // a steward reads only
});

test("the backend team adds a job: the owner team is picked in a searchable Select", async () => {
  const saved = { outcome: "external_job_saved", job: { ...EOD, code: "FX_CLOSE", name: "FX close" } };
  const stub = stubFetch({ [`GET ${URL}`]: LISTED, [`POST ${URL}`]: saved });
  renderWithTheme(<ExternalJobsView devUser={OLIVE.id} me={OLIVE} />, { env: "test" });
  fireEvent.click(await screen.findByTestId("external-job-add"));
  expect(screen.getByTestId("external-job-save").hasAttribute("disabled")).toBe(true);
  fireEvent.change(screen.getByTestId("external-job-code"), { target: { value: "FX_CLOSE" } });
  fireEvent.change(screen.getByTestId("external-job-name"), { target: { value: "FX close" } });
  const owner = screen.getByRole("combobox", { name: "Owner team" });
  fireEvent.click(owner);
  owner.focus(); // Mantine's Select reads a change to an unfocused input as autofill, not typing
  fireEvent.change(owner, { target: { value: "upstr" } });
  expect(screen.queryByRole("option", { name: "IT Operations L2" })).toBeNull();
  fireEvent.click(screen.getByRole("option", { name: "Upstream ops" }));
  fireEvent.click(screen.getByTestId("external-job-save"));
  expect((await screen.findByTestId("external-jobs-note")).textContent).toBe("FX_CLOSE: saved as version 1.");
  const post = stub.mock.calls.find(([u, init]) => String(u) === URL && init?.method === "POST")!;
  expect(JSON.parse(post[1]?.body as string)).toEqual({ code: "FX_CLOSE", name: "FX close", owner_team_id: OPS.team_id,
                                                        description: null });
});

test("a code with spaces or lower case is named before anything is sent", async () => {
  stubFetch({ [`GET ${URL}`]: LISTED });
  renderWithTheme(<ExternalJobsView devUser={OLIVE.id} me={OLIVE} />, { env: "test" });
  fireEvent.click(await screen.findByTestId("external-job-add"));
  fireEvent.change(screen.getByTestId("external-job-code"), { target: { value: "fx close" } });
  expect(screen.getByTestId("external-job-errors").textContent).toContain("A code");
  expect(screen.getByTestId("external-job-save").hasAttribute("disabled")).toBe(true);
});

test("an edit keeps the code and posts the next version to the job", async () => {
  const saved = { outcome: "external_job_saved", job: { ...EOD, version: 2, owner_team_id: L2.team_id } };
  const stub = stubFetch({ [`GET ${URL}`]: LISTED, [`POST ${URL}/${EOD.job_id}`]: saved });
  renderWithTheme(<ExternalJobsView devUser={OLIVE.id} me={OLIVE} />, { env: "test" });
  fireEvent.click(await screen.findByRole("button", { name: "Edit UPSTREAM_EOD" }));
  expect(screen.queryByTestId("external-job-code")).toBeNull();
  expect(screen.getByTestId("external-job-form").textContent).toContain("UPSTREAM_EOD");
  fireEvent.click(screen.getByRole("combobox", { name: "Owner team" }));
  fireEvent.click(screen.getByRole("option", { name: "IT Operations L2" }));
  fireEvent.click(screen.getByTestId("external-job-save"));
  expect((await screen.findByTestId("external-jobs-note")).textContent).toBe("UPSTREAM_EOD: saved as version 2.");
  const post = stub.mock.calls.find(([, init]) => init?.method === "POST")!;
  expect(JSON.parse(post[1]?.body as string)).toEqual({ name: "Upstream end of day", owner_team_id: L2.team_id,
                                                        description: "The upstream batch" });
});

test("a refused save says why", async () => {
  stubFetch({ [`GET ${URL}`]: LISTED,
              [`POST ${URL}`]: new Reply(422, { detail: "code_taken: 'UPSTREAM_EOD' is already an external job" }) });
  renderWithTheme(<ExternalJobsView devUser={OLIVE.id} me={OLIVE} />, { env: "test" });
  fireEvent.click(await screen.findByTestId("external-job-add"));
  fireEvent.change(screen.getByTestId("external-job-code"), { target: { value: "UPSTREAM_EOD" } });
  fireEvent.change(screen.getByTestId("external-job-name"), { target: { value: "Again" } });
  fireEvent.click(screen.getByRole("combobox", { name: "Owner team" }));
  fireEvent.click(screen.getByRole("option", { name: "Upstream ops" }));
  fireEvent.click(screen.getByTestId("external-job-save"));
  await waitFor(() => expect(screen.getByTestId("external-jobs-error").textContent).toContain("code_taken"));
});

test("External jobs is under Operate in the full menu, and under More for Olive and Eden", () => {
  expect(menuFor("dev-data-steward").groups.find((g) => g.label === "Operate")?.items).toContain("external-jobs");
  for (const persona of ["dev-operator", "dev-exceptions"]) {
    const menu = menuFor(persona);
    expect(menu.more).toContain("external-jobs");
    expect(menu.groups.flatMap((g) => g.items)).not.toContain("external-jobs");
  }
});
