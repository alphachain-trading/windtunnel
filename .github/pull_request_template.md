## What and why

## Decision to make
<!-- What the owner must approve. For ADR/glossary changes: exact old and new wording. -->

## Glossary and ADR changes
<!-- One line per changed entry or section; "none" if none. -->

## Deviations
<!-- From the issue, its recorded decisions and the approved plan; "none" if none. -->

## Evidence
<!-- Tests that pin the new behaviour; mutation probes with the observed failures
     (run each in a worktree with its own environment, from a committed state: edit one
     place, then `git diff`,
     `PYTHONDONTWRITEBYTECODE=1 python -m pytest -q --tb=line -rfE <targets>` and
     `git restore <file>`, with `git status` clean afterwards; paste the diff and
     pytest's output unchanged); every test added for a fix or guard, shown to fail with
     the fix reverted (observed failure here); fingerprint of demos/first_run before and
     after, both values as printed. -->

## Merge danger
<!-- Door: one-way (hard to reverse: schema, stored data, public interface) or two-way.
     Blast radius: one word, then optional detail. -->

## Follow-ups
<!-- Issues created, by number; "none" if none. -->

Fixes #

<!--
Wayfinder PRs only (CONTRIBUTING.md, "Wayfinder tickets"): put the ticket's full decision
summary under "What and why" and add the three sections below; delete them otherwise.
The three headings are binding: /drydock:post-merge <PR> reads them after the merge and posts or
applies their texts verbatim. Example blocks inside HTML comments are ignored.
-->

## Comments to post after merge

<!--
One block per target issue; the quoted text is posted verbatim.

**On #n:**

> Exact comment text, may span several quoted lines.
-->

## Issue edits after merge

<!--
One bullet per issue and place; one or more "old" → "new" pairs, separated by "; ".
The old text must occur exactly once in the issue body; no double quotes inside the
texts. Bullets without a pair are notes and are not applied.

- #n <where>: "old text" → "new text"
-->

## Map updates after merge

<!--
Add a bullet at the end of a map section (the quoted line is added verbatim):

"<Section>" line:

> - [Title](link): summary.

Append text to the one bullet of a section that contains <keyword>:

"<Section>", <keyword> bullet, append:

> Text to append.
-->
