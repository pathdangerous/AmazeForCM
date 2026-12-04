# Phase 7.31d: reset the demo to a fresh start

`python scripts/reset_demo.py --yes` with `DEMO_RESET=yes`, run with the app stopped. Branch `phase-7.31d` from `main`
`61a3521`. **No model call, no migration, no change to a guard or trigger.** The reset drops the whole schema, so no
append-only guard is asked to allow a delete.

## What a fresh demo needs (read in `docs/demo.md` and Part 0 of the local demo script)

Chosen: `alembic upgrade head`, `core.seed` (glossary) and `core.seed --demo` (3 demo products; Part 0 expects them).
Left out: `core.seed --demo-history` (run during the demo, not at setup); Part 0's git, `.replit`, process and Vite-cache
commands (they are not data).

## Assumptions (none changes scope)

1. "No products" means none made by use: the 3 `demo_` products of `--demo` are part of a first demo setup.
2. "The app's schema" is `current_schema()` of `DATABASE_URL` (`public` locally).
3. `DEMO_RESET=yes` is read from the process environment only, never `.env`, so a file cannot arm the reset.
4. Tests run on a scratch schema of `amaze_test`, which the name guard refuses: the full-reset tests call `reset()`, or
   `main()` with the name check replaced. The refusal tests use the real check.
5. A root must be strictly inside the repository: the repository folder itself is refused too, as is anything in `.git`.
   A root inside the repository that holds code is not detected (not asked).
6. Relative roots are read from the repository folder, as the app reads them.
7. The script does not look for a running app. The drop waits at most 10 s for a lock, then refuses.
8. The drop and create are one transaction; the migrations and seeds run after it. A failure there leaves an empty or
   half-built schema, and running the script again finishes it.
9. The files are emptied after the database is rebuilt.
10. The Replit wrapper cannot be run here: it is checked by reading only.

## Tests first (`tests/test_reset_demo.py`)

Refusal without `DEMO_RESET`, without `--yes`; refusal for a `_test` database with the rows still there; refusal for a root
outside the repository (and the repository itself) with nothing dropped; after a reset of a schema holding a feed, a load and
an extra glossary element, only the seed glossary and the demo products are left and the folders are empty.
