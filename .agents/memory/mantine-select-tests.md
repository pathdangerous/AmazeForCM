---
name: Mantine 9 Select in vitest
description: How to drive a searchable Mantine 9 Select/MultiSelect in backend-ui vitest tests without false failures
---
- A searchable `Select` has role `combobox` (not `textbox`); find it with `getByRole("combobox", { name: <label> })`.
- Mantine 9 treats a change event on an unfocused input as browser autofill and ignores the typed search. Call
  `input.focus()` before `fireEvent.change(...)`.
- jsdom has no `scrollIntoView`; the Select's search calls it. Stub `Element.prototype.scrollIntoView = vi.fn()`.
- Render with `renderWithTheme(ui, { env: "test" })` so the combobox dropdown renders without transitions.

**Why:** these three cost several RED/GREEN rounds in phase 7.41; each looked like an app bug but was a test-harness quirk.
**How to apply:** any new vitest test that types into a Mantine Select or MultiSelect search.
