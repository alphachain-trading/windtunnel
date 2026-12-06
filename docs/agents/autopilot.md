# Autopilot

One small, well-defined issue from triage to an open PR, without the owner in between.
The owner starts the run, reads the report and merges. Design and decisions:
[drydock#29](https://github.com/alphachain-trading/drydock/issues/29).

Borrowed patterns. From Ralph (Geoffrey Huntley; Matt Pocock's version): one issue per
run, a human-in-the-loop run before unattended ones, a recommended next step. From
obra/superpowers, `subagent-driven-development` and `requesting-code-review`, adapted:
separate roles with fresh context that hand over only files, the implementer's status
protocol, fixes by the same implementer, scoped re-reviews, a controller that never fixes,
a ledger that survives compaction, and the list of decisions taken on the owner's behalf.
Our own: the planner role, the two modes with hard stops, mutation probes, the review
checklist, decision comments on the issue.

## Start

The owner says:

```
follow docs/agents/autopilot.md for #n, mode supervised|autonomous,
planner <model>, implementer <model>
```

Without a mode: `supervised`. Without models: ask once, before anything else.

Starting a run is the owner's approval to work by this doc: the plan approved in pass A
stands in for the plan approval other instructions ask for; the merge stays with the
owner.

Suitable: a `p1`–`p3` issue without `wayfinder:*`, whose text and decision comments say
what to build; in `supervised`, an open question may instead be settled by asking the
owner. Not suitable: open design questions in `autonomous`, golden-run or stored-format
changes.

## Roles

Each role runs in its own context and gets files, never the session history. Only the
controller dispatches; no subagent dispatches subagents.

| Role | Runs as | Model | Writes |
|---|---|---|---|
| Controller | this session | owner's choice | ledger, decision comment, PR, report |
| Planner | subagent | per issue | plan |
| Reviewer | subagent, fresh per pass | Opus | preparation, review |
| Implementer | subagent | per issue | branch, commits, PR draft, report |

Every dispatch names the model explicitly, the role's section below, the input files and
the output file. A subagent writes its full output to that file and returns only its
status, commits (if any) and one line of summary. Where a part of a role's output does
not apply (tests, mutation probes, the test-ID diff on a docs-only change), the role
writes `none` with the reason.

## Modes

- `supervised`: stop on any escalation trigger and on a surviving mutation probe that
  is not shown to be equivalent (checklist C.3); ask one question with a recommendation;
  continue after the answer.
- `autonomous`: the controller decides escalation-trigger cases itself and reports them.
- **Hard stops in both modes** (a revert of the merge does not undo them, or existing
  rules require the owner's approval): ADR or glossary text; regenerating a golden
  reference; changing a stored format (schema version, pins); merge, push to `main`,
  deleting files, branches or data outside the working branch and `.autopilot/<n>/`.
  An owner's answer that shows ADR or glossary wording verbatim is the approval
  CLAUDE.md requires.

Escalation triggers; a decision belongs to the owner if one applies:

1. Hard to reverse: ADR or glossary text, stored formats, public interfaces.
2. Deviation from the spec (issue, decision comments, approved plan); any change to an
   existing test other than an addition.
3. New concept: parameter, term, dependency, rule.
4. Effect beyond the issue: several modules, other issues, milestone scope.
5. Unverifiable: no role can recompute or test the claim.

## Workspace and ledger

All files of run `n` live in `.autopilot/<n>/` (git-ignored). The ledger
`.autopilot/<n>/ledger.md` gets one line per dispatch, status, review round and
decision (`Decision: <what> — <why> — <if wrong>`). After a compaction, trust the
ledger and `git log` over your recollection; resume at the first step without a
ledger line.

## Flow

1. **Controller:** save the issue and its comments to `issue.md` (`gh issue view <n>`
   and `--comments`); dispatch the planner.
2. **Planner** → `plan.md`, status `PLANNED` or `UNSUITABLE` (with the reason; the
   controller stops).
3. **Reviewer pass A**, in two steps: first with `issue.md` only → `prep-A.md` (this
   step may run in parallel with the planner); then, resumed with `plan.md` →
   `review-A.md`. If the reviewer cannot be resumed, dispatch a fresh one with
   `prep-A.md` and `plan.md`.
4. **Plan fix loop** (Fix loop): findings go to the planner. In `supervised`, a
   question for the owner that the fix depends on is asked first, and the answer goes
   along with the findings.
5. **Controller:** classify every decision in the plan and every rejected finding by
   trigger; in `supervised` ask what is still open. Post the decisions as one comment
   on the issue, numbered after the last D-number there, each with its plan number, and
   marked `(autopilot, <mode>)`; read it back (CLAUDE.md).
6. **Implementer** → branch, commits, `pr.md` (template sections), `report.md`, status.
7. **Controller:** run `/mattpocock-skills:code-review` on the branch as in
   CONTRIBUTING.md (only if the diff touches the paths listed there), with `issue.md` and
   `pr.md`; the skill dispatches its own reviewers, which only the controller may do, with
   model Opus. Its findings go to the implementer as a fix round (Fix loop).
8. **Reviewer pass B** (fresh) with `issue.md`, `plan.md`, `report.md`, `pr.md` and the
   review package of the whole branch → `review-B.md`.
9. **Code fix loop**: findings go to the same implementer.
10. **Controller:** open the PR with the report on top (Report) and `pr.md` below; wait
    for CI on the head and read it back; a red CI is a finding for the implementer
    (Code fix loop). End with Next step.

Review package: `git log --oneline`, `git diff --stat` and `git diff -U10` of
`<base>..<head>` in one file `.autopilot/<n>/review-<base7>..<head7>.diff`, written by
the controller without reading it.

## Fix loop

Critical and Important findings enter the loop. Minor ones go along with the fix
request: the author fixes them where cheap; the rest go to the ledger and into the
report. A round is one fix by the author (planner or implementer, resumed with the
findings verbatim) and one scoped re-review by a fresh reviewer: each finding ADDRESSED
or NOT ADDRESSED, new breakage in the fix diff only. At most three rounds; then in
`supervised` stop, in `autonomous` rule on each open finding (ledger `Decision:`).

A finding the author rejects needs a ruling by the controller, recorded as a decision;
silent discards are forbidden. The controller never fixes anything itself.

Findings outside the task: the controller files them as CLAUDE.md says; an unproven
suspicion goes only into the report.

## Planner

Read `issue.md`, `CODING_STANDARDS.md`, `docs/agents/review-checklist.md` (sections A and
windtunnel), the ADRs, tests and code the issue touches. Write `plan.md` as in the usual
implement prompt: approach; decisions with alternatives, numbered P1, P2, … (only the
controller's issue comment assigns D-numbers); tests with the fault variant each catches;
mutation probes; parallel texts (`git grep`); implicit checks; existing test expectations
that change; expected values from an independent scratch script (script in the plan). Run
scratch code only outside the repo or in a separate `git worktree`. Do not create the
branch.

## Reviewer

Pass A, step 1: from `issue.md`, the ADRs and the code, write `prep-A.md`: risks, values
to recompute, plausible fault variants, before seeing the plan. Step 2: review
`plan.md` against `prep-A.md` and checklist section A. Pass B: review the branch
against checklist sections B, C and windtunnel; run the test-ID diff and the greps of
section C yourself.

Always: do not trust a plan or report; verify each claim against code, ADRs, issue and
the output of commands you run; recompute hand-derived values with your own script.
Read-only on the checkout; scratch code outside the repo or in a separate
`git worktree`. Findings as Critical / Important / Minor, each with file:line and
evidence; then a verdict.

## Implementer

Implement the approved plan on branch `<type>/<n>-<slug>`; commits as in CONTRIBUTING.md;
gate exactly as in CONTRIBUTING.md#quality; mutation probes from the plan. Do not run
`/mattpocock-skills:code-review`: it dispatches subagents, so the controller runs it.
Write `pr.md` and `report.md` (what was built, gate output, probe results, deviations
from the plan). Status: `DONE`, `DONE_WITH_CONCERNS`, `NEEDS_CONTEXT` or `BLOCKED` with
specifics. Push the branch; never push to `main`, never open the PR, never merge.

## Report (top of the PR body)

- **Autonomous decisions**, heaviest first: trigger class (1–5 or none), what was
  decided, the alternatives, why, the evidence, **if wrong**: the consequence and
  whether reverting the merge suffices. In `supervised` the owner's answers are listed
  as such. Every `Decision:` line of the ledger appears here.
- **Revert check**: one line, whether reverting the merge fully restores the previous
  state; if not, what has to be undone by hand. If the PR is closed unmerged: comment
  "superseded, PR closed unmerged" on the issue.
- **Effects outside the PR**: every GitHub write, with links.
- **Reviewer**: findings of passes A and B and what happened to each.
- **Retro due**: yes or no, with the reason. Due if a step of the run failed or was
  repeated by hand (a dispatch or resume failed, the gate was run by hand, the controller
  fixed something itself), or a fix loop reached its cap with findings open. Fix rounds
  within the cap are the process working. The owner starts `/mattpocock-skills:retro`;
  more than one fix round after the owner's review, or a defect found on `main` later,
  is judged by the owner.

## Next step

Recommend one issue to continue with, reasoned from native GitHub data (priorities,
blockers, milestone, `deferred` triggers), with the models and whether it suits the
autopilot and in which mode. A missing relation or priority is a triage finding to
report, not a gap to fill by guessing. The owner decides.
