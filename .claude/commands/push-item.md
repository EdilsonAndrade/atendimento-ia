---
description: Push the current branch, open a pull request and share its link
argument-hint: <optional Linear issue ID, e.g. EDI-157>
---

Work item: $ARGUMENTS (if empty, take the issue ID from the current branch name)

1. Check that the working tree is clean and the branch is not `main`. If not, stop and tell me.
2. Show me the branch name, the commits that will be pushed and a draft PR title and description: what changed, how to test it (the manual test flow), and a link to the Linear issue.
3. Wait for my ok. Do not push before that.
4. After my ok, push the branch with `git push -u origin <branch>` and open the PR against `main` with `gh pr create`.
5. Show me the PR link and add it as a comment on the Linear issue.