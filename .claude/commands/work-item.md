---
description: Read a Linear work item and take it through Spec Kit up to the task list
argument-hint: <Linear issue ID, e.g. ABC-123>
---

Work item: $ARGUMENTS

1. Use the Linear MCP tools to fetch the issue $ARGUMENTS: title, description, acceptance criteria, labels and comments.
2. If the issue is not found or Linear is not connected, stop and tell me. Do not invent the content.
3. Summarize the issue in a few lines and list anything unclear or missing (scope, inputs, expected output, acceptance criteria).
4. Create a branch from an up-to-date main named after the issue, for example `feat/ABC-123-short-title`.
5. Run /speckit.specify with the issue title, the description and the acceptance criteria as the feature description. Keep technology choices out of it.
6. Run /speckit.clarify. Ask me every open question following the "Questions" rule in CLAUDE.md, and wait for my answers.
7. Run /speckit.plan. The plan MUST pass the Constitution Check.
8. Run /speckit.tasks. Every feature task lists the tests that go with it.
9. STOP. Show me the paths of the spec, plan and tasks, a short summary of each, and the suggested commit message for these files.
10. Do not run /speckit.implement until I review the plan and the tasks and say "go".