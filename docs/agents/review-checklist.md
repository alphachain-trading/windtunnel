# Review checklist

Check procedures for plan and PR reviews, by a human, the planning chat or the
autopilot (`docs/agents/autopilot.md`). Each item names the incident it comes from. The
list holds procedures only, no claims about the domain: domain facts live in ADRs, the
glossary and decision comments, and are verified against the code, not taken from here.
An item that has not caught anything in a long while is a candidate for removal; a new
item needs an incident. Rules for code and tests themselves are in
`CODING_STANDARDS.md`; this list does not repeat them.

Who uses what in the autopilot: the planner applies section A and the windtunnel items
marked P; reviewer pass A checks section A and those items; the implementer applies the
items marked I; reviewer pass B checks sections B and C and all windtunnel items.

## Universal

### A. Preparation and plan

1. Read the issue, all its comments and every decision comment it links; check older texts
   (issue body, revisions) against later decisions and name each conflict (#164, #215: a
   test described as "unchanged" contradicted a later decision).
2. Read the ADR sections, tests and types the issue touches before proposing anything
   (#166; #224: the target type had no field for the value to write).
3. Run every claim about library or tool behaviour that a decision rests on, in the state
   the real code runs in; never reason it out (#186, #220; #234: a prototype that imported
   pyplot first hid that the restore deleted matplotlib's date converters).
4. Check required tests against existing ones: a test the issue asks for may already exist
   (#226).
5. When a coupling, guard or check goes away, list every check it covered implicitly,
   including loud failures of rewritten expressions (#213 → #214; #233:
   `(entry,) = active` became `active[0]` and stopped failing on two active intents).
6. Recompute every hand-derived value, label included, with an independent script (#176:
   a ledger path to equity; #215: a factor labelled with the wrong quantity).
7. Each test names the fault variant it catches, and each plausible variant changes an
   expected value; list a mutation probe for every distinction the spec draws, including
   every field of a new output (#193, #214; #226: a field had no probe).
8. A probe that catches by a crash instead of a wrong value is replaced by its silent
   variant, unless the real fault crashes the same way (#195, #215).
9. Prove claimed impossibilities and unreachable branches (by induction or by running),
   and check proposed probes and options against earlier decisions (#177, #193; #194,
   #220).
10. Count placeholders and items yourself before a spec says "exactly n" (#220: three
    asked, two present).
11. A fixture that changes global state restores the previous value, not a fixed one
    (#186).
12. Name every existing test expectation that will change, before the code; an unnamed
    change later is a stop (#215, #224).
13. Back a cost claim about new computation with a measurement (#226).
14. After a gap is found, search the same cause in neighbouring places (same-kind fields, other tables, other callers of the same check), not only the reported symptom (#200: the missing check for split `ratio`, PR #247).

### B. PR

1. Compare the diff with the approved plan and look for deviations on purpose; each one
   needs a recorded decision (#206, #220).
2. Check every claim in the PR text against code, issue and the CI log, including the test
   count (#155).
3. Look for untested guards and for loud checks lost in rewritten expressions (#233).
4. In a behaviour-preserving refactor, compare old and new expressions line by line (#206,
   #225, #226).
5. Compare anything the change renders or writes (figures, reports, files) old against
   new, with a baseline built from `main` (#234: 2 of 12 report figures differed).
6. Check every statement of user-facing or teaching text against the code (#235,
   commit 6076d78: four wrong statements in a notebook).
7. Baselines come from a `git worktree` of `main`, never from `git stash` (#167, #220:
   stash left an untracked file behind and a test downloaded real data).
8. Closing keywords (`fixes`, `closes`, `resolves` #n) appear only for the PR's own issue:
   `grep -n -i -E "(close[sd]?|fix(e[sd])?|resolve[sd]?) #[0-9]+"` on the body and on
   texts to post after the merge.
9. Read CI back on the PR head, and after the merge on the merge commit (#58).
10. For a gap found here, apply A.14.

### C. Test integrity

1. Test IDs: `pytest --collect-only -q` on `main` and on the branch; every vanished ID is
   justified in the PR.
2. Grep the diff for added `skip`, `xfail`, `--deselect`, `filterwarnings("ignore…")` and
   for changed tolerances (`approx`, `isclose`, `rel_tol`, `abs_tol`) in existing tests.
3. A surviving mutation probe is a stop, unless it is shown to be equivalent to the real
   code (#234: P4 after D9).

## windtunnel

1. [I] Fingerprints of the demos and golden runs before and after, computed from a
   baseline on `main`, read from the printed run directory with
   `read_run_result(<run dir>).fingerprint` (#225 D4 assumed the demos print it; none
   does, PR #228). A run reporting `new` instead of `reproduced` after a code change is
   expected (code identity, ADR 0004).
2. [P, I] Demos on real data run on copies of the local snapshots in a scratch data root,
   without a network: `WINDTUNNEL_DATA=<scratch> unshare -rn python demos/<name>.py`. A
   missing snapshot then fails with `SourceResponseError` instead of downloading; stop
   there (#225, #185).
3. [P] A new file in `demos/` without a `REPORT_DEMOS` entry runs in the subprocess test
   and downloads from Yahoo (#220).
4. Golden references are regenerated only by the owner (ADR 0007). Before
   `scripts/regenerate_golden.py`, run `uv sync --locked`: it removes a package that
   `uv.lock` does not pin (e.g. `pip` installed by an IDE), so the reference does not
   record it (#147, #356). Afterwards check that `local_modules[].commit` is a branch
   commit and that only the files expected for the reason changed (#67, #213, #224).
5. [I] Mutation probes in a worktree with its own environment (an autopilot run's worktree
   is one, #316), from a committed state: edit one place, then `git diff`,
   `PYTHONDONTWRITEBYTECODE=1 python -m pytest -q --tb=line -rfE <targets>` and
   `git restore <file>`; `git status` is clean afterwards. The diff and pytest's output go
   into the PR unchanged (#356 D1). Bytecode stays off: a same-size change restored within
   the same second left its bytecode behind (#144).
6. [I] The gate runs under bash with `set -o pipefail`; `git rebase --exec` runs `sh`, so
   wrap it in `bash -c '…'` (#41, #221).
7. [P] Known answers on random paths: check that the case separates the fault variants
   and produces enough events before fixing the tolerance; the Monte Carlo script goes
   into the PR (#163, #196, ADR 0007).
8. [P, I] An instrument's listing in a new demo or fixture is checked against a primary
   source for the whole period; Yahoo shows only today's exchange (#198, #220).
   Fetch SEC EDGAR filings with this command:
   ```
   curl -fsS -L --remove-on-error --proto '=https' --max-time 60 -A "${SEC_USER_AGENT:?set it to your name and email}" -o <file> <url>
   ```
   The User-Agent is your name and email from `SEC_USER_AGENT`, never a made-up or
   placeholder contact; if the variable is unset or empty, the shell stops before curl
   runs (#317, #329, #356).
