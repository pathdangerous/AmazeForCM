import { cleanup, screen } from "@testing-library/react";
import { afterEach, expect, test } from "vitest";
import { itemActions, profileItem, renderWithTheme } from "../../test/fixtures";
import ItemCard from "./ItemCard";

// Phase 7.36d: the profile summary's card. It is accepted, not approved or edited.
afterEach(cleanup);

const show = (over: Parameters<typeof profileItem>[0]) => renderWithTheme(
  <ItemCard item={profileItem(over)} actions={itemActions({ people: { "dev-operator": "Olive Operator" } })} />);

test("the summary card offers no Edit", () => {
  show({ pre_accepted: false, needs_decision: true });
  expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
  expect(screen.getByRole("button", { name: "Reject" })).toBeTruthy();
});

test("its button is Accept, not Approve", () => {
  show({ pre_accepted: false, needs_decision: true });
  expect(screen.getByRole("button", { name: "Accept" }).textContent).toBe("Accept");
  expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
});

test("a summary a person accepted says who, instead of pre-accepted", () => {
  show({ pre_accepted: true, needs_decision: false, accepted_by: "dev-operator" });
  expect(screen.getByText("accepted by Olive Operator")).toBeTruthy();
  expect(screen.queryByText("Pre-accepted")).toBeNull();
});

test("a summary the agent was sure of is still pre-accepted", () => {
  show({ pre_accepted: true, needs_decision: false, accepted_by: null });
  expect(screen.getByText("Pre-accepted")).toBeTruthy();
});
