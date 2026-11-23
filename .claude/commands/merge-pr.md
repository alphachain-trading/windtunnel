---
description: Merge an approved PR, clean up locally and verify the result on GitHub
argument-hint: <PR number>
disable-model-invocation: true
---

Merge PR #$ARGUMENTS. Running this command is the owner's merge approval (CONTRIBUTING.md,
Flow, step 3); it covers this PR only.

Rules:

- Run every command from the windtunnel project root.
- Read every result back from GitHub (`gh api`; `gh pr view --json` only where REST has
  no equivalent). When comparing a read-back text with what was written, ignore one
  trailing newline: `gh api --jq` appends one.
- Waiting for CI on a commit: poll `commits/<sha>/check-runs?per_page=100` until at
  least one check run exists and every one is completed. Stop and report if a
  conclusion is not `success`, or if the wait exceeds 15 minutes (a hang at process exit
  was #129).
- Stop and report at the first failed step; never retry a merge or rewrite history.
- Never start `/mattpocock-skills:retro`; the owner starts it.

Steps:

1. Read the PR head SHA (`gh api repos/{owner}/{repo}/pulls/$ARGUMENTS --jq .head.sha`)
   and wait for CI on it.
2. `gh pr merge $ARGUMENTS --merge`; read back `merged` and `merge_commit_sha`.
3. Apply CONTRIBUTING.md, Flow, step 4. Delete the local branch with `git branch -d`; if
   it refuses, stop and report (after a `--merge` merge and `git pull` it should not).
4. Read back and report:
   - each issue the PR closes (`gh pr view $ARGUMENTS --json closingIssuesReferences`):
     `state` and `state_reason` from `issues/<n>`;
   - per closed issue, the issues it was blocking (`issues/<n>/dependencies/blocking`):
     number, title, state and their remaining open blockers
     (`issues/<m>/dependencies/blocked_by`);
   - if a closed issue's parent is an open `wayfinder:map`: that `/post-merge
     $ARGUMENTS` is due (do not run it);
   - CI on the merge commit: wait for it, then report each check run's conclusion.
5. For each closed issue, append a "Merge" section with the merge SHA and the results of
   step 4 to its report: the newest file in `~/claude-reports/windtunnel/` whose name
   contains the issue number; without one, create `YYYY-MM-DD_HH-MM-<issue>-merge.md`
   there.
