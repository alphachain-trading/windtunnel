---
description: Merge an approved PR, clean up locally and verify the result on GitHub
argument-hint: <PR number>
---

Merge PR #$ARGUMENTS. Running this command is the owner's merge approval (CONTRIBUTING.md,
Flow, step 3); it covers this PR only.

Rules:

- Run every command from the windtunnel project root.
- Read every result back from GitHub (`gh api`; `gh pr view --json` only where REST has
  no equivalent). When comparing a read-back text with what was written, ignore one
  trailing newline: `gh api --jq` appends one.
- Stop and report at the first failed step; never retry a merge or rewrite history.
- Never start `/mattpocock-skills:retro`; the owner starts it.

Steps:

1. Read the PR head SHA (`gh api repos/{owner}/{repo}/pulls/$ARGUMENTS --jq .head.sha`)
   and wait until every check run on it (`commits/<sha>/check-runs`) is completed. Stop
   and report if any conclusion is not `success`, or if none completes within 15 minutes.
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
   - the check runs on the merge commit, waited for until completed, with their
     conclusions. Stop and report a failure, or a run not completed within 15 minutes
     (a hang at process exit was #129).
5. Append a "Merge" section with the merge SHA and the results of step 4 to the issue's
   report: the newest file in `~/claude-reports/windtunnel/` whose name contains the
   issue number; without one, create `YYYY-MM-DD_HH-MM-<issue>-merge.md` there.
