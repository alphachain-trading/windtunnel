# Coding standards

Judgement rules that no tool checks. Read before planning an issue;
`/mattpocock-skills:code-review` checks against them. Mechanical rules belong in ruff,
mypy, import-linter or a test, not here. A rule that has not prevented a real mistake is
removed.

## Design

1. Each rule, check or formula lives in exactly one place, the component that owns it. Do
   not re-check downstream what an upstream component guarantees, and do not keep a guard
   that no test can reach through the real entry point.
2. Fix a gap at its cause. No new status, flag, special branch or documented exception to
   cover it; an unavoidable workaround is time-boxed and its removal recorded on the
   triggering issue.
3. Enforce conventions through structure, not discipline: one type per lifecycle, the kind
   of a thing given by the method that receives it. A rule like "call this only once" is a
   design smell.
4. Order comes from data, not from call order: sort by a key derived from recorded facts
   instead of relying on which method a caller invokes first.
5. Queries have no side effects; derived state (status, book, feedback) is recomputed from
   recorded facts.
6. No defaults in run config or components (ADR 0004); a variant of a component's
   behaviour is a `kind` with its own required parameters, not an optional parameter.
7. No code for a case that is not shown to be reachable. If a decision depends on "if X
   happens", show in the code that X can happen; otherwise drop the decision.
8. No optimisation without a measurement. Estimate the order of magnitude per run and per
   sweep; without a measured bottleneck, open a `deferred` issue with a measurement trigger.

## Money and numbers

9. Money is `Decimal`; products are exact; round only where an ADR says, with its scale and
   mode, and never with a rounding `quantize` in a context that traps `Inexact`.
10. A rounded total is apportioned by the largest-remainder method, ties in processing
    order: the shares add up exactly and none has a sign its exact share lacks (a
    non-negative total split by non-negative weights gives no negative share). Never "the
    last takes the difference".
11. A float enters exact arithmetic only through the conversion an ADR names:
    `price_from_float` for prices (ADR 0006), its stored decimal form
    (`Fraction(repr(f))`) for the scale factor (ADR 0003, ADR 0005); never through a
    float product. A new entry point needs an ADR decision first.

## Tests

12. Choose hand-derived cases so that each plausible wrong implementation changes at least
    one expected value (rounding mode, binary vs decimal form, sum vs per-part split, tie
    order). A case every alternative passes proves nothing.
13. An assertion that something did not happen needs a positive control in which the same
    assertion fails; assertions on log text match the specific line, not a bare substring.
14. No test machinery for a path another test already takes.

## Docs and stored formats

15. An ADR, glossary or coding-standards change updates every parallel text in other ADRs
    and the glossary in the same commit: `git grep -i` its key terms, and list each hit in
    the plan with its new wording or "unchanged". Formats of the snapshot and run config
    belong in their ADR, not only in docstrings.
16. Every stored format (snapshot, run config, run result, each artifact kind) has a test that
    pins its layout to its version number, like `test_the_result_schema_is_pinned_to_its_version`.

## Notebooks and demos

17. A tutorial is a notebook for a user learning one part of windtunnel, a strategy or any
    other part, not a research log: it shows how to use that part and how to read its
    results.
18. No references to milestones, issues, PRs, commits, ADRs or decision numbers in
    notebooks or other demo code; those stay on GitHub. Glossary terms are fine.
19. One idea per sentence; short sentences, plain words.
20. Each markdown cell says in 2–5 sentences what the next code cell does and what to look
    for in its output, in varied wording. A sequence of steps is a numbered list, parallel
    items a bullet list; key terms are bold at first use.
21. Each parameter gets its function and the reason for its value, without repeating the
    value.
22. Supporting numbers go in a table or plot, not in prose.
23. Caveats (survivorship bias, look-ahead bias, limits of the data or model) go in one
    short section at the end.
24. A notebook's markdown names parameters, not their values. Values, and numbers that
    follow from parameters or the run, are printed by a code cell as formatted output. A
    number kept in markdown for a good reason must match the code; this is checked before
    the PR.
