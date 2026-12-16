# windtunnel

Framework for repeatable testing and comparison of trading strategies, including
parameter sweeps and optimisation.

## Setup
- Install uv once; create the environment: `uv sync --python 3.14` (first time; afterwards `uv sync`) — dev tools and the package, editable; exact versions in `uv.lock`
- Activate the venv: `source .venv/bin/activate` (Python 3.14, project minimum 3.13)
- Update dependencies: `uv lock --upgrade` in its own PR; set the ruff `rev` in `.pre-commit-config.yaml` to the locked ruff version in the same PR
- Once: `pre-commit install` — **pre-commit with ruff is active** (ruff-check `--fix`, ruff-format)

## Commands (from the project root)
- Lint: `ruff check .`
- Format: `ruff format .`
- Typecheck: `mypy .`
- Tests: `python -m pytest -q` (single file: `python -m pytest -q tests/<file>.py`)
- Import contracts: `lint-imports`
- Architecture doc: `python scripts/architecture_graph.py check` (`write` regenerates `docs/architecture.md`)

## Structure
- `src/windtunnel/`: the package, one subpackage per module (see `docs/architecture.md`)
- `tests/`: pytest tests
- `demos/`: runnable example scripts and templates; public windtunnel API only (import-linter), each run by `tests/test_demos.py`
- `docs/architecture.md`: generated from the import-linter contracts in `pyproject.toml`; never edit by hand
- `CODING_STANDARDS.md`: judgement rules; read before planning an issue
- `GLOSSARY.md`: domain terms; `docs/adr/`: architecture decision records (template and rules in `docs/adr/README.md`)

## Glossary

- GLOSSARY.md is a **draft**. Entries imported from ../statarb_sim are
  lookup material, not binding. Rename or drop them when the new design
  needs it.
- Prefer established industry terms. Check every new glossary entry
  against them and propose better ones where they exist.
- Never take a term from ../statarb_sim into code or docs without an
  explicit decision.

## Orientation
- Prefer institutional standards, established industry practice, vocabulary and
  concepts, and the literature. Do not reinvent what exists; avoid rabbit holes known
  to be empty.
- Every recommendation names its precedent (literature, library, industry term) or
  says there is none.
- A rejected option (ADR "Rejected options", or an issue closed as not planned) is
  proposed again only when its documented trigger is met.

## Conventions
- Exceptions only via `# noqa: <code>  # reason` or `# type: ignore[<code>]  # reason`; no blanket ignores in the configuration.
- ruff does not format `*.md` (`extend-exclude`), since docs contain code quotes.
- Paths in code, scripts and docs are relative to the repo root and resolved from it, never from the current working directory. New Markdown links use `/`-prefixed repo-root paths; existing relative links stay. Runtime data (snapshots, run results, artifacts) is resolved from its configured root (ADR 0002, ADR 0004); stored records hold IDs or root-relative paths, never absolute ones.

## Workflow
@CONTRIBUTING.md
Autopilot runs: `docs/agents/autopilot.md`; review checklist: `docs/agents/review-checklist.md`.

## Claude-specific rules
- Before working on an issue: read `gh issue view <n>` and, separately, `gh issue view <n> --comments`. GitHub state wins over docs.
- Findings outside the task: do not fix them. Search open and closed issues first (`gh issue list --state all --search`), by cause and fix (the mechanism), not only by symptom or file; if an issue covers it, add the new evidence there as a comment. File a new issue only if the finding produces a wrong stored result, breaks a documented user path, or blocks the open milestone: `gh issue create` with label `needs-triage`, the origin in the issue body ("Found while working on #n") and a priority suggestion (`p1`–`p3`, milestone if applicable). Otherwise list it in the PR body as an accepted minor. A finding in the project's own tooling (`scripts/`, test infrastructure, drydock) also names a maintained replacement or states that none was found after a search; triage decides replace or fix before any run.
- /drydock:merge-pr, /drydock:post-merge, /drydock:map-graph and /drydock:read-back come from the drydock plugin (alphachain-trading/drydock, 0.3.0 or later). Report defects in them there, not here.
- Record decisions made with me immediately via `gh issue comment` on the issue they concern (see CONTRIBUTING.md). If no issue holds a decision, create one with label `needs-triage` and the decision in the body. At the end of a session, list decisions not yet recorded and propose where each goes.
- When creating an issue that belongs to a map, set its parent relation to that map, or to the epic the map delegates to, at creation (native GitHub sub-issue).
- After every GitHub write, read back and verify the result. Compare a written text (issue body, PR body, comment) with the file you sent only via `/drydock:read-back`, never an improvised `gh` command: improvised read-backs failed although the write was correct (#254, #262, #259). Never report a blocked or failed command as done.
- Create PRs with `gh pr create`.
- Use terms as defined in `GLOSSARY.md`, consistently in code, docs and issues. If a term is missing, ambiguous, badly named or conflicts with the glossary, stop and ask; propose a definition or change, do not add it or invent a local name.
- Never add or change a glossary entry or ADR text without my explicit approval: propose, then wait. My approval given in the current conversation counts (e.g. during a /grill-with-docs or /wayfinder session). Approved wording is written verbatim; any addition or change is shown as old → new and approved before the commit. Record the change in its own commit as usual.
- If a decision with me affects more than one module or the overall architecture, propose an ADR draft in `docs/adr/` using the template. Issue-specific decisions stay issue comments.
- Glossary and ADR changes go in their own commit and are listed in the PR description.
- ../statarb_sim is read-only. Never modify it from this project, except via a PR there that I explicitly request.

## Language
- Always respond in English, regardless of the language I write in. 
- Exception: if I explicitly ask for another language, use it until I say otherwise or the session ends.

## Agent skills

### Issue tracker

Issues live in GitHub Issues of this repo, accessed via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Canonical label strings (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`), plus `wayfinder:*` for `/wayfinder`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: `GLOSSARY.md` and `docs/adr/`. See `docs/agents/domain.md`.
