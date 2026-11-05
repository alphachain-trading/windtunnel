# Triage Labels

The skills speak in terms of five canonical triage roles. This repo uses the canonical label strings unchanged.

| Label                | Meaning                                                 |
| -------------------- | ------------------------------------------------------- |
| `needs-triage`       | Not yet prioritised, whatever its origin                |
| `needs-info`         | Waiting on reporter for more information                |
| `ready-for-agent`    | Fully specified, ready for an AFK agent                 |
| `ready-for-human`    | Requires human implementation                           |
| `wontfix`            | Will not be actioned                                    |

For findings outside the current task, state the origin in the issue body ("Found while working on #n").

When a skill mentions a role (e.g. "apply the AFK-ready triage label"), use the corresponding label string from this table.

## Wayfinder labels

`/wayfinder` uses its own labels. They are the only labels a map and its tickets carry, never a triage label.

| Label                 | Meaning                                                |
| --------------------- | ------------------------------------------------------ |
| `wayfinder:map`       | The map: one issue tracking the way to a destination   |
| `wayfinder:research`  | Ticket resolved by reading sources (AFK)               |
| `wayfinder:prototype` | Ticket resolved by a cheap concrete artifact (HITL)    |
| `wayfinder:grilling`  | Ticket resolved by conversation (HITL)                 |
| `wayfinder:task`      | Manual work that unblocks a decision (HITL or AFK)     |
