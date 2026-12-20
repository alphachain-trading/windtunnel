# Contributing

Status lives only on GitHub. Docs reference issues and epics by full link, never by
copying their state.

## Terms

- **Milestone**: a goal with a set of issues.
- **Epic**: an issue with the label `epic`; its issues are native sub-issues of it.
  Its brief lives in `docs/epics/<issue#>-<slug>/`.
- **Issue**: one unit of work or one finding.
- **Branch / PR**: the vehicle for one logical change and its review.

## Flow

issue → branch → commits → PR → merge.

1. Read the issue including comments before starting.
2. Branch from `main`, commit in small self-contained steps, open a PR.
3. **Merging is a human decision.** Claude creates the PR and merges only after
   explicit approval.
4. After merge: `git pull` on `main`, `git fetch --prune`, delete the local branch.
   GitHub deletes the remote branch on merge.

## Conventions

- One branch per logical change, usually one issue; closely related small issues may
  share one. Branch name: `<type>/<issue#>-<slug>` (e.g. `feat/3-parameter-sweep`).
  Trivial docs/chore changes may go without an issue (branch `<type>/<slug>`).
- Commits reference issues with `refs #n`, or `Fixes #n` when they resolve one.
  Formatting changes are never mixed with logic changes.
- Labels (this list is the single source for their meanings):
  - `needs-triage`: not yet prioritised, whatever its origin.
  - `needs-info`: waiting on the reporter for more information.
  - `ready-for-agent`: fully specified, ready for an AFK agent.
  - `ready-for-human`: requires human implementation.
  - `wontfix`: will not be actioned.
  - `p1`–`p3`: priority.
  - `epic`: tracking issue for a group of related issues (native sub-issues).
  - `deferred`: postponed until a stated trigger; the issue stays open.
  - `wayfinder:map`, `wayfinder:research`, `wayfinder:prototype`,
    `wayfinder:grilling`, `wayfinder:task`: used by `/wayfinder`, see the skill.
- Never keep hand-maintained lists of issues (task lists, status tables) in issues or
  docs; status lives only in native GitHub data. Generated content (the map graph) is
  allowed.
- Discarded issues are closed as "not planned".
- Findings outside the task are not fixed. First search open and closed issues
  (`gh issue list --state all --search`) by cause and fix (the mechanism), not only by
  symptom or file. If an issue already covers a finding, add the new evidence there as a
  comment. Open a new issue (`gh issue create`) only if the finding produces a wrong
  stored result, breaks a documented user path, or blocks the open milestone: label
  `needs-triage`, a priority suggestion (`p1`–`p3`, milestone if applicable), and the
  origin in the issue body ("Found while working on #n"). Also allowed: a `deferred`
  issue whose body names a trigger, a checkable condition under which it becomes due.
  Otherwise list it in the PR
  body under "Follow-ups" as an accepted minor. A finding in the project's own tooling
  (`scripts/`, test infrastructure, drydock) also names a maintained replacement or
  states that none was found after a search; triage decides replace or fix before any
  run.
- Substantive decisions about an issue (approach, intended behavior, scope, discard,
  priority rationale) are recorded as a comment on that issue: decision plus
  reasoning in 1–3 sentences. Pure bookkeeping (labels, milestones, sub-issues) gets
  no comment; the GitHub timeline already records it.
- Everything in the repo (code, comments, docs, commits, issues) is in English.
- The legacy repo statarb_sim (tag legacy-freeze) is a read-only quarry: code and ideas
  may be taken selectively, its output is not a target.

## Quality

Before opening a PR run, from the project root:

```
set -o pipefail
ruff check . && ruff format --check . && mypy . && lint-imports \
  && python scripts/architecture_graph.py check && python -m pytest -q
```

`set -o pipefail` keeps a failing step failing when the gate's output is piped (e.g.
into `tail`); without it a pipe returns only the last command's status.

If the diff touches `src/`, `tests/`, `scripts/`, `demos/`, `docs/adr/` or `GLOSSARY.md`, then run `/mattpocock-skills:code-review` on the branch diff; fix each finding or justify it in the PR. Write the PR description as a draft file first (see PR description) and pass it to the review with the issue, so the spec axis checks the recorded decisions and evidence; then open the PR with `gh pr create --body-file <draft>`.

After a merge, the owner starts `/mattpocock-skills:retro` in the same session only if a defect reached `main` or produced a silently wrong result, a PR needed more than one round of fixes after review, or a process step (tool, command, gate) failed or had to be repeated by hand because of the tool or the rules; a mis-invocation corrected on the next try is not a trigger. A defect caught in plan or PR review is the process working, not a trigger. A retro proposes at most one change, prefers a mechanical check over a written rule, and checks whether an existing rule can be removed or merged; no change is a valid result.

`pre-commit` (ruff) runs on commit. Tests are never weakened or skipped to get green.

Test guards and invariants through the real entry point, not through internal helpers.

## PR description

Use `.github/pull_request_template.md`; write "none" where a section does not apply. The `pr` skill may shape the prose; the template's sections and order take precedence.

## Wayfinder tickets

The PR is the single review artifact.

- The PR description contains the ticket's full decision summary (under "What and why") and the exact text of
  every planned comment on other tickets (constraints, open points).
- Those comments are posted only after the merge.
- The PR uses `Fixes #n`; the merge is the approval and closes the ticket. After the
  merge, the agent posts the comments and adds the ticket's line to the map's
  "Decisions so far".
- Follow-ups go under the binding headings "Comments to post after merge", "Issue
  edits after merge" and "Map updates after merge", in the format of
  `.github/pull_request_template.md`. Right after the merge, the agent applies them
  with `/drydock:post-merge <PR>`.
- The map's dependency graph (between `<!-- graph:start -->` and `<!-- graph:end -->`)
  is generated from native GitHub data by the drydock plugin's map-graph script, refreshed by
  `/drydock:post-merge` (in the open map that is the parent of the closed ticket) and by
  `/drydock:map-graph <map issue>`, and never edited by hand; it is derived content, not
  wording. Closed maps are never rewritten.
- Follow-up issues are created during the ticket session, before the PR is opened, each
  with its parent relation to the ticket's map, or to the epic the map delegates to; the
  PR lists them by number. If the PR is closed without merge, its follow-ups are closed
  as not planned.
- A ticket without file changes has no PR: the agent posts the decision comment, the
  owner approves in the conversation, the agent closes the ticket.
