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

The rules for changing the glossary and ADRs, and for terms that are missing, ambiguous or in conflict with the glossary, are in [CLAUDE.md](/CLAUDE.md), Claude-specific rules.

## Use the glossary's vocabulary

When your output names a domain concept (in an issue title, a refactor proposal, a hypothesis, a test name), use the term as defined in `GLOSSARY.md`. Don't drift to synonyms the glossary explicitly avoids.

## Flag ADR conflicts

If your output contradicts an existing ADR, surface it explicitly rather than silently overriding:

> _Contradicts ADR-NNNN (its title), but worth reopening because…_
