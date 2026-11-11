---
description: Refresh the generated dependency graph in the wayfinder map
argument-hint: <map issue number>
allowed-tools: Bash(python scripts/map_graph.py:*)
---

Refresh the Mermaid dependency graph in the wayfinder map issue #$ARGUMENTS.

Use it after a grilling or any other step that creates sub-issues of the map or
changes their state, labels or blocked-by relations. `/post-merge` runs it
automatically as its last step.

Rules:

- Run every command from the windtunnel project root, with the venv active.
- Use only `scripts/map_graph.py`. The graph is generated from native GitHub data;
  never edit the block between `<!-- graph:start -->` and `<!-- graph:end -->` by
  hand and never write the map body yourself.

Steps:

1. Run `python scripts/map_graph.py apply $ARGUMENTS`.
   - Exit code 1: stop and report the printed error; do not retry by hand. This
     includes an issue that is not an open `wayfinder:map` issue: the script then
     writes nothing, and a closed map is never rewritten.
   - Exit code 2 (missing argument): ask for the map issue number.
2. Report the last line: `graph updated` (the map changed) or `graph unchanged`.

For a dry run, `python scripts/map_graph.py check <map issue>` prints the graph and
whether the map would change, without writing anything.
