---
description: Prepare a commit for the current work item and commit only after my approval
argument-hint: <optional Linear issue ID, e.g. EDI-157>
---

Work item: $ARGUMENTS (if empty, take the issue ID from the current branch name)

1. Run the quality gates from CLAUDE.md. If any fails, stop and show me what failed.
2. Show me `git status` and a short summary of the diff, grouped by file. Make sure `.env`, `.mcp.json` and any secret stay out of the commit.
3. Write a commit message in Conventional Commits format: `type(<issue-id>): short summary`, then a blank line and a body with 2 to 5 bullets describing what changed and why.
4. End the message with a blank line and a Co-Authored-By line for Claude, as Claude Code adds by default. Do not mention Claude or AI anywhere else in the message.
5. Show me the message and wait for my ok. Do not commit before that.
6. After my ok, stage only the files you listed and commit with that exact message. Show me the commit hash.
7. Do not push. Tell me I can run /push-item when I want to open the PR.