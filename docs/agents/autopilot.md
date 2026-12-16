# Autopilot

One small, well-defined issue from triage to an open PR, without the owner in between.
The owner starts the run, reads the report and merges. Design and decisions:
[drydock#29](https://github.com/alphachain-trading/drydock/issues/29). This doc changes
only when a run shows a defect on `main`, a wrong result, or a stop or owner
intervention caused by a gap in its rules
([#269](https://github.com/alphachain-trading/windtunnel/issues/269)).

Borrowed patterns. From Ralph (Geoffrey Huntley; Matt Pocock's version): one issue per
run, a human-in-the-loop run before unattended ones, a recommended next step. From
obra/superpowers, `subagent-driven-development` and `requesting-code-review`, adapted:
separate roles with fresh context that hand over only files, the implementer's status
protocol, fixes by the same implementer, scoped re-reviews, a controller that never fixes,
a ledger that survives compaction, and the list of decisions taken on the owner's behalf.
From the GitHub Copilot coding agent: a draft PR opened early from an empty plan commit,
with the plan as its body. Our own: the planner role, the two modes with hard stops,
mutation probes, the review checklist, decision comments on the issue.

## Start

The owner says:

```
follow docs/agents/autopilot.md for #n, mode supervised|autonomous,
planner <model>, implementer <model>
```

Without a mode: `supervised`. Without models: ask once, before anything else.

Starting a run is the owner's approval to work by this doc: the plan approved in pass A
stands in for the plan approval other instructions ask for; the draft PR of Flow step 2
is the PR that CONTRIBUTING.md#quality opens after the review: its final body is set in
step 10; the merge stays with the owner.

Suitable: a `p1`–`p3` issue without `wayfinder:*` or `needs-triage` (issues filed by agents
carry it until the owner has triaged them), whose text and decision comments say
what to build; in `supervised`, an open question may instead be settled by asking the
owner. Not suitable: open design questions in `autonomous`, golden-run or stored-format
changes.

## Roles

Each role runs in its own context and gets files, never the session history. Only the
controller dispatches; no subagent dispatches subagents.

| Role | Runs as | Model | Writes |
|---|---|---|---|
| Controller | this session | owner's choice | ledger, the run's worktree (create, remove), decision comments, plan commit, draft PR, question comments, PR body with the report |
| Planner | subagent | per issue | plan |
| Reviewer | subagent, fresh per pass | Opus | preparation, review, question check |
| Implementer | subagent | per issue | commits, `pr.md`, report |

Every dispatch names the model explicitly, the role's section below, the input files, the output file and, once it exists, the run's
worktree by absolute path. A subagent writes its full output to that file and returns only its
status, commits (if any) and one line of summary. Where a part of a role's output does
not apply (tests, mutation probes, the test-ID diff on a docs-only change), the role
writes `none` with the reason.
A role's work ends with its hand-back. If the hand-back notice says the subagent still
runs background work, the controller stops it (`TaskStop`) before the next step and
records it in the ledger, with what was running.

## Modes

- `supervised`: stop on any escalation trigger and on a surviving mutation probe that
  is not shown to be equivalent (checklist C.3); ask one question as in Questions to
  the owner; continue after the answer.
- `autonomous`: the controller decides these cases itself (ledger `Decision:`) and
  reports them.
- **Hard stops in both modes** (a revert of the merge does not undo them, or existing
  rules require the owner's approval): ADR or glossary text; regenerating a golden
  reference; changing a stored format (schema version, pins); merge, push to `main`,
  deleting files, branches or data outside the working branch and `.autopilot/<n>/`; a
  conflict inside the spec, where its literal rule yields a result its stated purpose
  rules out (#304 D5).
  An owner's answer that shows ADR or glossary wording verbatim is the approval
  CLAUDE.md requires.

Escalation triggers; a decision belongs to the owner if one applies:

1. Hard to reverse: ADR or glossary text, stored formats, public interfaces.
2. Deviation from the spec (issue, decision comments, approved plan); any change to an
   existing test, other than an addition, that the issue or its decision comments do
   not ask for.
3. New concept: parameter, term, dependency, rule.
4. Effect beyond the issue: several modules, other issues, milestone scope.
5. Unverifiable: no role can recompute or test the claim.

## Questions to the owner

Each question carries its context: the topic in one sentence, the options, a
recommendation with evidence (file:line, ADR, decision comment) and its precedent
(literature, library, industry term, or "none"), and **if wrong**: the consequence of a
wrong choice.
The model question of Start is exempt; every other question arises after step 2, so the draft PR exists.

1. Write the question to `question-<k>.md`; dispatch a fresh reviewer (question check).
2. If the check does not hold, the controller revises the recommendation and has it checked again; a revised recommendation that keeps the approved plan and spec needs no question: the controller rules and records it (ledger `Decision:`).
3. Post the question and the check's result as a comment on the draft PR. In the
   selection dialog ask a short question, understandable on its own, that links to
   that comment.
4. An answer that is itself a question is not a decision: answer it with evidence and
   ask the same question again.
5. An answer covers the consequences its question named (options, if wrong); a consequence it did not name that meets a trigger is a new question, asked together with the others from the same answer.
6. Ledger: `Decision:` with the answer and whether it followed the recommendation.

## Workspace and ledger

All files of run `n` live in `.autopilot/<n>/` (git-ignored). The ledger
`.autopilot/<n>/ledger.md` gets one line per dispatch, status, review round,
question to the owner, owner's answer and decision
(`Decision: <what> — <why> — <if wrong>`). Each line under the `#` header reads
`<time> <phase> <text>`, the text naming the step and the time taken from `date -Iseconds`
by the command that appends the line, never typed. The first such line opens the run: it is
written before anything else, with phase `rest`.

From step 2 the run works in its own git worktree, `.autopilot/<n>/worktree`, on the run's
branch, with its own environment (`uv sync --python 3.14` there; the main checkout's
editable install would test the main checkout's sources). Every command on the branch
runs there with that environment (`cd <worktree> && source .venv/bin/activate && …`).
The other files of `.autopilot/<n>/` stay in the main checkout; roles get them by absolute
path. The controller removes the worktree (`git worktree remove`) when the run ends, at
step 10 or with an early stop's `end` line, since git refuses to delete a branch a worktree
uses; never with `--force`: if git refuses (uncommitted or untracked work), the worktree
stays and the report says why. A resumed run adds it again from the branch
(`git worktree add .autopilot/<n>/worktree <branch>`, without `-b`, then
`uv sync --python 3.14`). A resumed run that cannot reach an earlier role dispatches a
fresh one of the same model with that role's files (implementer: `plan.md`,
`report.md`, `pr.md`, the branch); this is not a failed resume.
Until the worktree exists (the planner,
pass A step 1), roles read `main` itself (`git show main:<path>` or a scratch worktree of
`main`), not the main checkout's working tree.

The phase names what runs from this line until the next one: `plan`, `review-plan`,
`fix-plan`, `re-review-plan` (steps 2–4), `implement`, `review-code`, `fix-code`,
`re-review-code` (steps 6, 7), `review-b`, `fix-b`, `re-review-b` (steps 8–10), `owner`,
`rest`, and `end` on the last line. `fix-*` is an author working on that stage's findings,
`re-review-*` its scoped re-review. With several subagents running it is the first of
theirs in this list; `owner` only while a question is open (or the run is stopped) and no
subagent runs; otherwise `rest`, a question check included. A run that stops early writes
an `owner` line and then an `end` line; a resumed run deletes that `end` line, so the stop
counts as waiting for the owner.

After a compaction, trust the ledger and `git log` over your recollection; resume at the
first step without a ledger line.

## Flow

1. **Controller:** save the issue and its comments to `issue.md` (`gh issue view <n>`
   and `--comments`); dispatch the planner.
2. **Planner** → `plan.md`, status `PLANNED` or `UNSUITABLE` (with the reason; the
   controller stops). On `PLANNED` the controller creates the branch
   `<type>/<n>-<slug>` from `main` in the run's worktree (`git worktree add -b <branch>
   .autopilot/<n>/worktree main` from the main checkout, then `uv sync --python 3.14`
   there), adds an empty commit `chore: plan for #<n>` with
   the body line `refs #<n>` (`git commit --allow-empty`), pushes it and opens a draft
   PR with `plan.md` as its body
   (`gh pr create --draft --title "<type>: <summary>" --body-file`; the summary in the style of the commit subjects).
3. **Reviewer pass A**, in two steps: first with `issue.md` only → `prep-A.md` (this
   step may run in parallel with the planner); then, resumed with `plan.md` →
   `review-A.md`. If the reviewer cannot be resumed, dispatch a fresh one with
   `prep-A.md` and `plan.md`.
4. **Plan fix loop** (Fix loop): findings go to the planner. In `supervised`, a
   question for the owner that the fix depends on is asked first (Questions to the
   owner), and the answer goes along with the findings. After each round the controller
   sets the draft PR's body to the current `plan.md`.
5. **Controller:** classify by trigger every decision in the plan and every controller
   ruling so far, rejected findings included.
   A D-number goes to each decision a reader of the issue needs (approach, behaviour, scope, every trigger case); layout details such as file and test names stay in the plan; findings filed as issues share one D-number.
   In `supervised` ask what is still open (Questions to the owner). Post the
   decisions as one comment on the issue, numbered after the last D-number there, each
   with its plan number or the finding it rules on, and marked `(autopilot, <mode>)`;
   read it back (CLAUDE.md).
   Later decisions of this kind, owner answers and controller rulings alike, are posted at once as further decision comments, numbered on and marked the same way; read each back.
6. **Implementer**, in the run's worktree on the controller's branch → commits, `pr.md` (template sections),
   `report.md`, status.
7. **Controller:** run `/mattpocock-skills:code-review` on the branch as in
   CONTRIBUTING.md (only if the diff touches the paths listed there), with `issue.md` and
   `pr.md`; the skill dispatches its own reviewers, which only the controller may do,
   naming model Opus in each dispatch; foreground or background is free, the controller
   acts after both reviewers have reported. Its findings go to the implementer (Fix loop).
8. **Reviewer pass B** (fresh) with `issue.md`, `plan.md`, `report.md`, `pr.md` and the
   review package of the whole branch → `review-B.md`.
9. **Code fix loop**: findings go to the same implementer.
10. **Controller:** post the final `plan.md` as a comment on the PR and read it back; wait
    for CI on the head and read it back; a red CI is a finding for the implementer (Code
    fix loop). Then write the `end` ledger line, set the draft PR's body to the report on
    top (Report), with a link to that plan comment, and `pr.md` below
    (`gh pr edit --body-file`); run checklist B.8 on that body; adjust the title if needed
    (`gh pr edit --title`); mark the PR ready (`gh pr ready`); remove the run's worktree (Workspace and ledger). End
    with Next step.

If the run stops after step 2, the draft PR stays open as the record; the owner closes it or resumes the run.

Review package: `git log --oneline`, `git diff --stat` and `git diff -U10` of
`<base>..<head>` in one file `.autopilot/<n>/review-<base7>..<head7>.diff`, written by
the controller without reading it.

A scoped re-review gets the package of the fix diff (from the head before the fix to the new head); for a plan fix in step 4, which is no commit, the package is `diff -U10` of the plan saved before the fix against the new `plan.md`, in `.autopilot/<n>/plan-r<k>.diff` for round k.

The flow as a sequence: who acts, with which artifact, by step number. The text above
holds the rules; a change to the flow changes this diagram in the same PR.

```mermaid
sequenceDiagram
    participant O as Owner
    participant C as Controller
    participant P as Planner
    participant R as Reviewer
    participant I as Implementer
    participant G as GitHub/CI
    Note over O,C: Q = question to the owner, after step 2
    O->>C: start prompt (issue, mode, models)
    G->>C: 1 issue and comments to issue.md
    C->>P: 1 issue.md
    C->>R: 3 pass A step 1: issue.md
    R->>C: 3 prep-A.md
    P->>C: 2 plan.md
    Note over C: 2 worktree with the branch and its environment
    C->>G: 2 branch, plan commit, draft PR with plan.md
    C->>R: 3 pass A step 2: plan.md
    R->>C: 3 review-A.md
    C->>P: 4 findings and owner answers
    P->>C: 4 plan.md fixed
    C->>R: 4 scoped re-review: fix-diff package
    R->>C: 4 re-review
    C->>G: 4 PR body set to plan.md
    C->>R: Q question-k.md
    R->>C: Q question-k-check.md
    C->>G: Q question comment on the draft PR
    O->>C: Q answer
    C->>G: 5 decision comment on the issue, later ones as further comments
    C->>I: 6 plan.md and worktree
    I->>G: 6 commits pushed
    I->>C: 6 pr.md, report.md, status
    C->>R: 7 code-review skill: issue.md, pr.md, model Opus
    R->>C: 7 code-review skill findings
    C->>I: 7 findings
    C->>R: 7 scoped re-review: fix-diff package
    C->>R: 8 pass B: issue.md, plan.md, report.md, pr.md, branch package
    R->>C: 8 review-B.md
    C->>I: 9 findings
    I->>G: 9 fix commits pushed
    C->>R: 9 scoped re-review: fix-diff package
    G->>C: 10 CI on the head
    C->>G: 10 plan comment, PR body (report, pr.md), title, ready
    Note over C: 10 worktree removed
    C->>O: 10 report and next step
```

## Fix loop

Critical and Important findings enter the loop. Minor ones go along with the fix
request: the author fixes them where cheap; the rest go to the ledger and into the
report.
If a review has only Minor findings, there is no round: they go to the ledger and into the report.
A round is one fix by the author (planner or implementer, resumed with the
findings verbatim) and one scoped re-review by a fresh reviewer: each finding ADDRESSED
or NOT ADDRESSED, new breakage in the fix diff only. At most three rounds per loop (steps 4, 7 and 9 each); then in
`supervised` stop, in `autonomous` rule on each open finding (ledger `Decision:`).

A finding the author rejects needs a ruling by the controller, recorded as a decision;
silent discards are forbidden. The controller never fixes anything itself.

Findings outside the task: the controller files them as CLAUDE.md says, each with a
realistic scenario, not only a reachable edge case; an unproven suspicion or an edge case
without such a scenario goes only into the report. Another instance of the issue's
mechanism that a reviewer finds stays in the run if its fix is small (the same kind of
change in another place, without a further design choice): it enters the fix loop; the
widening is a trigger-4 case (Modes), recorded as a decision (ledger `Decision:`, decision
comment as in step 5).

## Planner

Read `issue.md`, `CODING_STANDARDS.md`, `docs/agents/review-checklist.md` (sections A and
windtunnel), the ADRs, tests and code the issue touches. Write `plan.md`: approach;
decisions with alternatives, numbered P1, P2, … (only the
controller's issue comments assign D-numbers); tests with the fault variant each catches;
mutation probes; parallel texts (`git grep`); implicit checks; existing test expectations
that change; expected values from an independent scratch script (script in the plan). Run
scratch code only outside the repo or in a separate `git worktree`. Do not create the
branch. For a bug, search open and closed issues for its mechanism (CLAUDE.md); if an earlier
issue had the same one, the plan fixes the whole class, or, if that is beyond the issue, the
status is `UNSUITABLE` with the request to rewrite the issue as a class-level issue first
(one mechanism, three issues:
[#259](https://github.com/alphachain-trading/windtunnel/issues/259),
[#267](https://github.com/alphachain-trading/windtunnel/issues/267),
[#313](https://github.com/alphachain-trading/windtunnel/issues/313)).

## Reviewer

Pass A, step 1: from `issue.md`, the ADRs and the code, write `prep-A.md`: risks, values
to recompute, plausible fault variants, before seeing the plan. Step 2: review
`plan.md` against `prep-A.md`, checklist section A and the class rule of Planner. Pass B: review the branch
against checklist sections B, C and windtunnel; run the test-ID diff and the greps of
section C yourself.

Question check: verify the recommendation in `question-<k>.md` and its evidence against
code, ADRs and decision comments → `question-<k>-check.md`: holds or does not hold, with
evidence and a verdict.

Always: do not trust a plan or report; verify each claim against code, ADRs, issue and
the output of commands you run; recompute hand-derived values with your own script.
Read-only on the main checkout and the run's worktree;
pass B reads the branch in the worktree; scratch code outside the repo or in a separate
`git worktree`. Findings as Critical / Important / Minor, each with file:line and
evidence; then a verdict.

## Implementer

Implement the approved plan in the run's worktree, on the branch the controller
created; commits as in
CONTRIBUTING.md; gate exactly as in CONTRIBUTING.md#quality; mutation probes from the
plan. Do not run `/mattpocock-skills:code-review`: it dispatches subagents, so the
controller runs it.
Write `pr.md` and `report.md` (what was built, gate output, probe results, deviations
from the plan). Status: `DONE`, `DONE_WITH_CONCERNS`, `NEEDS_CONTEXT` or `BLOCKED` with
specifics. Push the branch; never push to `main`, never open, edit or mark the PR ready,
never merge.

## Report (top of the PR body)

- **Autonomous decisions**, heaviest first: trigger class (1–5 or none), what was
  decided, the alternatives, why, the evidence, **if wrong**: the consequence and
  whether reverting the merge suffices. In `supervised` the owner's answers are listed
  as such, each with whether it followed the recommendation. Every `Decision:` line of
  the ledger appears here.
- **Revert check**: one line, whether reverting the merge fully restores the previous
  state; if not, what has to be undone by hand. If the PR is closed unmerged: comment
  "superseded, PR closed unmerged" on the issue.
- **Phase durations**: the output of `python scripts/phase_durations.py
  <absolute path of .autopilot/<n>/ledger.md>`, run in the run's worktree, pasted
  unchanged. A run that stops early ends its ledger as
  Workspace and ledger says and puts the table in its report too.
- **Effects outside the PR**: every GitHub write, with links.
- **Reviewer**: findings of passes A and B and what happened to each.
- **Retro due**: yes or no, with the reason. Due on a trigger of CONTRIBUTING.md#quality,
  and also if a dispatch or resume within one session failed (even if its effect took place), the controller
  fixed something itself, or a fix loop reached its cap with findings open. A check that
  sends work back to its author (pre-commit hook, gate, fix rounds within the cap) is the
  process working. The owner starts `/mattpocock-skills:retro`; more than one fix round
  after the owner's review, or a defect found on `main` later, is judged by the owner.

## Next step

Recommend one ready issue (open, no open blocker, neither `needs-triage` nor `deferred`)
from the current milestone, the open one on GitHub, by priority, then blocked-by order,
reasoned from native GitHub data. If no milestone or more than one is open, say so and ask
the owner. Outside the milestone only a fix for a silent wrong result or a near-miss on
`main` qualifies. If the milestone has no ready issue, say so and ask the owner; do not
fall back to the backlog. State in one line how the issue advances the milestone, the
models, and whether it suits the autopilot and in which mode. A missing relation or
priority, or a `deferred` issue whose trigger is met, is a triage finding to report, not a
gap to fill by guessing. The owner decides.
