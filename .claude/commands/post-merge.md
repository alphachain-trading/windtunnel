---
description: Apply the post-merge follow-ups listed in a merged PR's description
argument-hint: <PR number>
allowed-tools: Bash(python scripts/post_merge.py:*)
---

Apply the follow-ups of PR #$ARGUMENTS.

Rules:

- Run every command from the windtunnel project root, with the venv active.
- Use only `scripts/post_merge.py`. It takes every text from the PR body by
  script, checks each item on GitHub by content and applies only missing or open
  items. Never retype, shorten or rephrase a follow-up, and never post or edit
  anything yourself.
- Never merge, never edit repository files, never touch an item whose state is
  `differs`, `manual` or `skipped (no open map)`.
- The map is the open `wayfinder:map` parent of the ticket the PR closes (native
  relation). Without one, map updates are skipped and listed for decision; comments
  and issue edits still proceed.

Steps:

1. Run `python scripts/post_merge.py apply $ARGUMENTS`.
   - Exit code 2: the PR is not merged or its linked issue is not closed. Stop and
     report the printed preconditions.
   - Exit code 1: the map lookup failed before anything was written. Stop and report
     the printed error.
   - Any other error: stop and report it; do not retry by hand.
2. Show the printed table (item | expected | state before | action) and the path
   of the saved report (`~/claude-reports/<repo>/<timestamp>-post-merge-<PR>.md`).
3. List every `differs`, `manual` or `skipped (no open map)` item and every
   `verify failed` action for the owner's decision, with the full texts from the report. Notes are not applied.
4. Report the "Map graph" section separately: the script refreshes the generated
   dependency graph as its last step, after all follow-ups, in the open
   `wayfinder:map` issue that is the native parent of the ticket the PR closes.
   Without one it reports `graph: skipped (no open map)`. A `failed:`
   line there does not affect the follow-ups or the exit code; report it and suggest
   `/map-graph <map issue>` once the cause is fixed.

Running the command a second time must change nothing: every item then shows
`present` or `done`, and the map graph shows `graph unchanged`.

For a dry run, `python scripts/post_merge.py check <PR>` prints the same table
without writing anything and without the merge precondition.
