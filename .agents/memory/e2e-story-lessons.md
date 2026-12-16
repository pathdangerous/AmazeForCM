---
name: E2E story lessons
description: Non-obvious product behaviours that broke Playwright demo stories (drift type changes, value patterns, impact panels)
---
- Accepting a drift "type change" records the decision only. The code casts to the glossary element's type, so a
  column whose values no longer cast (integer → text) fails the load (`failed_rolled_back`), not held. The element needs
  a glossary `update` (new data_type) before the new go-live, and the stored file needs another Load now.
  **Why:** cost several story iterations in 7.42. **How to apply:** any story or fixture with a type change.
- Exception value patterns collapse runs: "USD" is `A`, "USd" is `Aa` (not `AAA`). Mock rules keyed on patterns must
  use that shape.
- Impact panels (glossary upload, drift) load asynchronously; `isVisible({timeout})` does not wait. Wait on the panel
  text, then tick `impact-seen`.
- Exception manager rows show the status only ("fix proposed"); the fix action ("Waive:", "Refer to the provider:") is
  in the Details drawer, and the drawer shows stale data if opened before the list re-reads.
