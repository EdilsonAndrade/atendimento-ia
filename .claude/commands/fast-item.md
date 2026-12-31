---
description: Quick change straight to code, with no Linear issue and no Spec Kit
argument-hint: <the change you want, in your own words>
---

Change: $ARGUMENTS

Use this only for small, low-risk changes (config, tooling, copy, a small fix or tweak).

1. Read the relevant code and follow the project constitution and CLAUDE.md.
2. If the change would alter the API contract in contracts/, the data model, or touch more than about 5 files, stop and suggest /new-item instead.
3. Run `git checkout main && git pull`, then create a branch named `chore/<short-kebab-name>` or `fix/<short-kebab-name>`.
4. Show me a plan of 3 to 5 lines (files to change and why), then implement it without waiting, unless something is unclear; in that case ask first, following the "Questions" rule in CLAUDE.md.
5. Add or update unit tests for any behavior you change.
6. Run all quality gates (lint, typecheck, tests). Fix failures until they are green.
7. Show me a short summary of the diff and suggest a Conventional Commits message. Do not commit until I say ok, and never push.