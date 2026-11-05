# Domain Docs

How the engineering skills should consume this repo's domain documentation when exploring the codebase.

## Before exploring, read these

- **`GLOSSARY.md`** at the repo root.
- **`docs/adr/`**: read ADRs that touch the area you're about to work in. Template and rules are in `docs/adr/README.md`.

## File structure

Single-context repo:

```
/
├── GLOSSARY.md
├── docs/adr/
│   ├── 0000-template.md
│   └── README.md
└── src/
```

## Changing the glossary or ADRs

Never change an existing glossary definition or ADR without explicit approval. This overrides any skill that creates or updates these files on its own. Such changes go in their own commit and are listed in the PR description.

## Use the glossary's vocabulary

When your output names a domain concept (in an issue title, a refactor proposal, a hypothesis, a test name), use the term as defined in `GLOSSARY.md`. Don't drift to synonyms the glossary explicitly avoids.

If a term is missing, ambiguous or conflicts with the glossary, stop and ask. Propose a definition; do not add it yourself.

## Flag ADR conflicts

If your output contradicts an existing ADR, surface it explicitly rather than silently overriding:

> _Contradicts ADR-0007 (event-sourced orders), but worth reopening because…_
