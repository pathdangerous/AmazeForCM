---
name: Phase workflow on Replit
description: Standing constraints for phase prompts in this repo (git, tests, reviewer) that are not in the code
---
- Phase prompts ask: edit files only with file tools (never sed/shell); stage files by name; never touch `.replit`
  (it is always ` M`, leave it unstaged); one commit on the phase branch, pushed, not merged.
- On Replit run only the pytest and UI test files added or changed; never the full suite. Playwright only when the
  prompt names a story (stop "Run baseline" first: it holds 8000/5173/5174; restart it after). No video here: the Nix
  Chromium has no Playwright ffmpeg.
- Git writes need `DANGEROUSLY_ALLOW_GIT=1`.
- Python is the vendored 3.14 at `.runtime/python/cpython-3.14-linux-x86_64-gnu/bin/python3.14` with
  `PYTHONPATH=.runtime/baseline-packages:.`; unset the AZURE_OPENAI_* env vars when running pytest. ruff is not installed.
- `.claude/agents/reviewer.md`, named by phase prompts, does not exist here (as of 2026-12-14): report the reviewer as not run.

**Why:** the user's phase prompts repeat these rules; a `sed` slip in 7.41 had to be reported as a deviation.
**How to apply:** at the start of every phase prompt.
