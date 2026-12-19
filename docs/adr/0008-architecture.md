# 0008. Architecture: layers and module boundaries

## Status

Proposed

Date: 2026-11-15

Amended: 2026-11-15 ([#17](https://github.com/alphachain-trading/windtunnel/issues/17)):
the kernel may hold pure, I/O-free functions that define a value type's canonical form
or construction, namely the run config's canonical form and the conversion of a float
to a price; the run config and run result types live in the kernel; Python signatures
are fixed in code by the walking skeleton
([#53](https://github.com/alphachain-trading/windtunnel/issues/53)); below the top-level
packages only what the import-linter contracts need is fixed.

Amended: 2026-11-15 ([#49](https://github.com/alphachain-trading/windtunnel/issues/49)):
the component-kind subpackages of `windtunnel.components` are named in the singular after
the glossary term in snake_case (`strategy`, `portfolio_construction`, `risk_manager`,
`commission`, `borrow`, `slippage`); the example is now
`windtunnel.components.strategy.statarb` instead of
`windtunnel.components.strategies.statarb`.

Amended: 2026-11-20 ([#68](https://github.com/alphachain-trading/windtunnel/issues/68)): new
top-level package `windtunnel.importers` for the importers of real sources; it may import
only `kernel` and `snapshot`, no framework package imports it, and only it imports
`yfinance` and `exchange_calendars`. Data acquisition no longer lives in or below
`windtunnel.snapshot`.

Amended: 2026-11-21 ([#100](https://github.com/alphachain-trading/windtunnel/issues/100)): a
backend declares its supported fill conventions on the backend class, readable without
constructing it; the Run layer rejects an unsupported one before the run ID, not before the
first step.

Amended: 2026-11-22 ([#60](https://github.com/alphachain-trading/windtunnel/issues/60)): the
Engine passes each fill's commission from Portfolio accounting to Order management and the
marks of step 2 to the decision pipeline; Order management builds the intent book and the
feedback, and an event-driven backend's adapter only buffers its events until step 1.

Amended: 2026-11-22 ([#61](https://github.com/alphachain-trading/windtunnel/issues/61)): the
Engine triggers the settlement of internal crosses and supplies the reference price; the
Run layer wires no reference-price function into Order management; Portfolio accounting
returns each fill's commission lines.

Amended: 2026-11-22 ([#65](https://github.com/alphachain-trading/windtunnel/issues/65)): new
pure module `windtunnel.intent_pnl` for the intent book's arithmetic, imported by Order
management and Analysis, so Analysis does not import Order management; Persistence stores
run results and artifacts, Analysis computes artifacts and owns their current versions.

Amended: 2026-11-22 ([#90](https://github.com/alphachain-trading/windtunnel/issues/90),
[ADR 0004](0004-run-config-and-provenance.md)): the kind packages of
`windtunnel.components` are public API; each exports its built-in components, and run
configs name them as `windtunnel.components.<kind>:<Class>`, not by their modules.

Amended: 2026-11-27 ([#104](https://github.com/alphachain-trading/windtunnel/issues/104)): the
kernel's exception for pure functions is a criterion (canonical form, construction or
validation of a kernel value type) instead of a list of two; the shared validation of
component parameters falls under it.

Amended: 2026-11-29 ([#96](https://github.com/alphachain-trading/windtunnel/issues/96),
[ADR 0001](0001-causality-contract.md)): the obligations include the refit at the first
session of the period.

Amended: 2026-11-29 ([#177](https://github.com/alphachain-trading/windtunnel/issues/177)):
new top-level package `windtunnel.report` for reports (ADR 0006, Reports); it may import
`kernel`, `persistence` and `analysis`, no framework package imports it, and only it
imports `quantstats`, which is part of the optional extra `report`.

Amended: 2026-12-01 ([#194](https://github.com/alphachain-trading/windtunnel/issues/194)):
StatArb's module structure is laid out in the brief of epic #191.

Amended: 2026-12-02 ([#220](https://github.com/alphachain-trading/windtunnel/issues/220)):
Persistence writes and reads trace records; the refit context has a trace sink, so the
open point on observing a refit is closed.

Amended: 2026-12-13 ([#297](https://github.com/alphachain-trading/windtunnel/issues/297)):
the Cost model gives the round-trip cost; Run gives the decision pipeline a round-trip
cost function and the initial capital for the cost estimate of ADR 0005.

Amended: 2026-12-19 ([#188](https://github.com/alphachain-trading/windtunnel/issues/188)):
Run passes Analysis the last session's marks and the period's cash dividends from the
snapshot; Analysis still does not import the snapshot.

## Context

[#4](https://github.com/alphachain-trading/windtunnel/issues/4) decided windtunnel's
layers and what crosses each boundary. Later decisions changed parts of its table:

- [ADR 0003](0003-decision-pipeline.md) placed risk management in a decision pipeline
  between the strategy and the Engine, and a module outside the Engine for the blotter
  and the audit trail.
- [ADR 0005](0005-strategy-interface.md) gave the strategy its intent book and feedback
  instead of the portfolio view.

This ADR records the current state: the layers, their packages, the dependency
direction, the wiring and the obligations of the Engine and every backend. The #4 table
is history. Everything the other ADRs decide is referenced, not restated:
[ADR 0001](0001-causality-contract.md) (causality contract),
[ADR 0002](0002-snapshot.md) (snapshot), ADR 0003 (decision pipeline),
[ADR 0004](0004-run-config-and-provenance.md) (run config and provenance), ADR 0005
(Strategy interface), [ADR 0006](0006-run-result-contract.md) (run-result contract) and
[ADR 0007](0007-validation-approach.md) (validation). The backend choice is
[ADR 0009](0009-backend-choice.md); it has its own lifecycle.

An external backend must be able to replace the native backend later without changing
the Engine interface. #4 therefore required a check against the NautilusTrader research
([NautilusTrader v2 facts](../research/nautilustrader-v2.md),
[#12](https://github.com/alphachain-trading/windtunnel/issues/12)), so the interface is
not shaped around the native backend.

Terms are used as defined in [GLOSSARY.md](../../GLOSSARY.md). Decided in
[#16](https://github.com/alphachain-trading/windtunnel/issues/16).

## Decision

### Layers and packages

Each layer or module is one top-level subpackage of `windtunnel`, named after its
glossary term in snake_case. The kernel is the only exception, because it is not a
domain term.

| Layer or module | Package | Placement | What crosses the seam |
| --- | --- | --- | --- |
| Kernel | `windtunnel.kernel` | Bottom. Plain value types shared by several layers (e.g. Instrument, Session, Fill convention, Order, Fill, the portfolio view, the run config, the run result), with no logic beyond validation. One narrow exception: pure, I/O-free functions that define a kernel value type's canonical form, construction or validation, e.g. the run config's canonical form (ADR 0004), the conversion of a float to a price ([ADR 0006](0006-run-result-contract.md)) and the validation of component parameters ([#104](https://github.com/alphachain-trading/windtunnel/issues/104)), which components need and may import only from the kernel. Named after the shared kernel of domain-driven design. | Value types. |
| Data (snapshots) | `windtunnel.snapshot` | Read only by the Run layer and by the Engine and its backends; strategies never read it. The snapshot request, the writer and the synthetic source live here; the importers of real sources live in `windtunnel.importers`. | Snapshot by snapshot ID (ADR 0002). |
| Importers | `windtunnel.importers`, e.g. `windtunnel.importers.yfinance` | One module per real source: fetches the source's responses through the download cache, maps them to the snapshot format and hands them to the snapshot writer. Called by scripts, demos and tests; no framework package imports it. | Snapshot request in; snapshot ID out (ADR 0002). |
| Strategy interface | `windtunnel.strategy_interface` | Own small module: the Strategy protocol, intents, the data view protocol, the intent book, feedback and the cost estimate. | ADR 0005. |
| Decision pipeline | `windtunnel.decision_pipeline` | Between the strategies and the Engine: the Portfolio construction and Risk manager interfaces and netting. The Run layer assembles strategy, Portfolio construction, Risk manager and netting, with Order management, and the cost estimate's round-trip cost function and the run's initial capital, bound in. | Data view and portfolio view in; orders with order IDs out. The Engine never sees intents (ADR 0003). |
| Order management | `windtunnel.order_management` | Outside the Engine: blotter, audit trail, the mapping from orders to allocations and intents, settlement of internal crosses, and the intent book and feedback built from allocation outcomes. | Records, targets, fates, allocations and the decision's marks from the pipeline; orders, fills, expiries and each fill's commission lines by order or fill ID, and per due decision the reference price at its fill slot, from the Engine; the intent book and the feedback back to the pipeline (ADR 0003, ADR 0005). |
| Engine | `windtunnel.engine` | The Engine interface, plus the shared functions every backend adapter calls, whoever drives the session loop: data view construction, the reference price and evaluating the refit schedule. Optionally a reference session loop, which the native backend uses and other backends need not use. | See the obligations below. |
| Backends | `windtunnel.backends.<name>`; Stage 1: `windtunnel.backends.native` | One subpackage per backend, each behind its backend adapter. No backend types cross the Engine interface. | ADR 0009. |
| Portfolio accounting | `windtunnel.portfolio_accounting` | Outside the Engine; single source of truth for positions per instrument, cash, costs and PnL. The portfolio view goes to Portfolio construction and the Risk manager; the strategy does not receive it. | Fills and marks in; portfolio view, each fill's commission lines and accounting results out. |
| Cost model | `windtunnel.cost_model` | Pure module, not a layer: the interfaces for commission, borrow and slippage, and the round-trip cost they give together. | Fill quantities and prices, positions and reference prices in; cost lines, slipped prices and round-trip costs out (ADR 0004). |
| Intent PnL | `windtunnel.intent_pnl` | Pure module, not a layer: the average-cost arithmetic of the intent book and the replay order of an intent's allocations ([ADR 0005](0005-strategy-interface.md), Intent book). Order management uses it for the intent book, Analysis for `per_intent_pnl` (ADR 0006, Per-intent PnL). | Allocation rows in; per leg filled quantity, average entry price, realized PnL and commission out, and unrealized PnL at a mark. |
| Run | `windtunnel.run` | The Run layer: takes a run config and returns a run result. It wires everything, writes the run metadata and is the process boundary for parallel runs. | Run config in; run result out (ADR 0004, ADR 0006). |
| Persistence | `windtunnel.persistence` | Own module: writes and reads run results, artifacts and trace records, with their layout and atomic writes. | Run result, artifacts and trace records (ADR 0006). |
| Analysis | `windtunnel.analysis` | Reads stored run results, plus the last session's marks and the period's cash dividends that Run takes from the snapshot (ADR 0006, Trade list); computes artifacts, owns the current version of each kind and applies the stale rule; Persistence stores them. | Stored run results, the last session's marks and the period's cash dividends in; artifacts out (ADR 0006). |
| Report | `windtunnel.report` | Writes reports, derived views of one stored run result, from the current artifacts that Analysis reads. Called by scripts, demos and tests; no framework package imports it. | Run directory in; report file under `<run dir>/reports/` out ([ADR 0006](0006-run-result-contract.md), Reports). |
| Experiments | `windtunnel.experiments` | On top of the Run layer; never calls the Engine. | Run configs out; run results back. |
| Components | `windtunnel.components`, e.g. `windtunnel.components.strategy` | Implementations of every component kind: strategies, Portfolio construction, Risk manager, commission, borrow, slippage. The Run layer loads them by their public path (ADR 0004). | Their component kind's interface. |

Below these top-level packages, the framework fixes only the module structure that the
import-linter contracts need ([#49](https://github.com/alphachain-trading/windtunnel/issues/49)); the
rest emerges in the code issues of epic
[#51](https://github.com/alphachain-trading/windtunnel/issues/51). StatArb's module structure
is cut in [#19](https://github.com/alphachain-trading/windtunnel/issues/19) and laid out
in the brief of epic [#191](/docs/epics/191-stage-3-statarb/README.md). Test components
live in `tests/components/` (ADR 0007), not in the package.

### Dependency direction

A package may import only the packages listed for it:

| Package | May import |
| --- | --- |
| `kernel` | no other windtunnel package |
| `snapshot` | `kernel` |
| `importers` | `kernel`, `snapshot` |
| `strategy_interface` | `kernel` |
| `cost_model` | `kernel` |
| `intent_pnl` | `kernel` |
| `portfolio_accounting` | `kernel`, `cost_model` |
| `order_management` | `kernel`, `strategy_interface`, `intent_pnl` |
| `decision_pipeline` | `kernel`, `strategy_interface`, `order_management` |
| `engine` | `kernel`, `snapshot`, `strategy_interface`, `portfolio_accounting`, `order_management` |
| `backends.<name>` | `engine`, `kernel`, `snapshot`, `strategy_interface`, `portfolio_accounting`, `order_management`, `cost_model` (the slippage interface); never another backend |
| `persistence` | `kernel` |
| `analysis` | `kernel`, `persistence`, `intent_pnl` |
| `report` | `kernel`, `persistence`, `analysis` |
| `run` | every framework package except `experiments`, `importers` and `report` |
| `experiments` | `run`, `persistence`, `analysis`, `kernel` |

Rules behind the table:

- Portfolio accounting and the Cost model never import the Engine or any backend.
- Only the Run layer imports `windtunnel.backends`; `windtunnel.engine` imports no
  backend.
- The framework never imports `windtunnel.components`. Each component kind imports only
  its own interface and the kernel: strategies the Strategy interface; Portfolio
  construction and the Risk manager the Decision pipeline interface and the Strategy
  interface types (intents, intent book, data view; ADR 0003); commission, borrow and
  slippage the Cost model interface.
- No framework package imports `windtunnel.importers`; scripts, demos and tests may. Only
  `windtunnel.importers` imports `yfinance` and `exchange_calendars`, which are an
  optional extra.
- No framework package imports `windtunnel.report`; scripts, demos and tests may. Only
  `windtunnel.report` imports `quantstats`, which is an optional extra.
- Order management does not import the Engine. The Engine supplies the reference price
  at a decision's fill slot when it triggers the settlement of that decision's internal
  crosses (ADR 0003), so fill slot and reference price are computed only in
  `windtunnel.engine`.
- The intent book's arithmetic lives only in `windtunnel.intent_pnl`. Order management and
  Analysis both import it, so Analysis never imports Order management and
  `per_intent_pnl` cannot diverge from the intent book (ADR 0006, Per-intent PnL).

### Wiring

The Run layer validates the run config, verifies the snapshot, builds the components
from their import paths and assembles the decision pipeline, which gets a round-trip
cost function that Run builds from the run's commission, slippage and borrow, and the
run's initial capital, for the cost estimate of ADR 0005. It passes Portfolio
accounting and Order management to the Engine through their own interfaces, runs the
backend named by the run config's `backend` field, hands the run result to Persistence
and then calls Analysis on the stored run result, with the last session's marks and the
period's cash dividends from the snapshot, which writes its artifacts through
Persistence (ADR 0006). Neither Portfolio
accounting nor the Cost model knows the Engine or any backend.

The step order of ADR 0001 is an obligation of every backend, not a driver every backend
must run: an external backend may drive its own loop (e.g. through an `on_bar`
callback) and calls the shared functions of `windtunnel.engine` from its adapter. The
causality contract test through Run verifies the result (ADR 0007).

### Engine and backend obligations

Every backend, the native one included, meets each item. The list was checked against
the NautilusTrader research (#12); items that are natural for the native backend are
stated as outcomes, so an external backend can meet them by other means. Python
signatures are fixed in code by the walking skeleton
([#53](https://github.com/alphachain-trading/windtunnel/issues/53)), within this checklist.

- For each session, the step order of ADR 0001: book fills, run the mark-to-market,
  refit on sessions the refit schedule picks and at the first session of the period, run
  the decision pipeline, queue orders
  ([ADR 0001](0001-causality-contract.md)). Whoever drives the loop.
- Declare the supported fill conventions on the backend class, readable without
  constructing the backend; the Run layer fails before the run ID on an unsupported one
  ([ADR 0001](0001-causality-contract.md), [ADR 0004](0004-run-config-and-provenance.md)).
- Build the data view and evaluate the refit schedule, including the refit at the first
  session of the period, with the shared functions of `windtunnel.engine`, never from
  backend data
  ([ADR 0001](0001-causality-contract.md), [ADR 0005](0005-strategy-interface.md)).
- Call the decision pipeline at decision time with the marks of step 2 and receive
  orders with order IDs; know no intents ([ADR 0003](0003-decision-pipeline.md),
  [ADR 0005](0005-strategy-interface.md)).
- The fill price before slippage equals the reference price at the order's fill slot
  ([ADR 0003](0003-decision-pipeline.md)).
- Apply the run's slippage component to the reference price, always adverse
  ([ADR 0004](0004-run-config-and-provenance.md)).
- An order fills only at its fill slot; otherwise it expires, with a missing price
  or "after end of period" as the reason ([ADR 0001](0001-causality-contract.md),
  [ADR 0004](0004-run-config-and-provenance.md)).
- Never reject an order on the backend's own accounting or margin checks; any
  rejection outside the defined expiry reasons fails the run. The backend's internal
  accounting is never read out, and its commission is zero
  ([#4](https://github.com/alphachain-trading/windtunnel/issues/4)).
- Stage 1: one complete fill per order at one price; partial fills are
  [#42](https://github.com/alphachain-trading/windtunnel/issues/42)
  ([ADR 0005](0005-strategy-interface.md)).
- Report fills and expiries by order ID in windtunnel types in step 1: fills to Order
  management and Portfolio accounting, expiries to Order management; then pass the
  commission lines Portfolio accounting computed for each fill on to Order management. An
  event-driven backend's adapter only buffers its events until step 1; Order management
  builds the intent book and the next decision's feedback from them
  ([ADR 0001](0001-causality-contract.md), [ADR 0003](0003-decision-pipeline.md),
  [ADR 0005](0005-strategy-interface.md)).
- In step 1, trigger the settlement of the internal crosses of each decision whose fill
  slot is due, with the reference price at that slot, in the same pass as that decision's
  net orders; in the final step, expire the crosses of each decision whose fill slot lies
  after the period end with "after end of period". A decision without crosses is a no-op
  ([ADR 0003](0003-decision-pipeline.md)).
- Be named by the run config's `backend` field, which is part of the run config ID;
  take randomness only from a `seed` parameter
  ([ADR 0004](0004-run-config-and-provenance.md)).
- A repeat run gives the same fingerprint ([ADR 0004](0004-run-config-and-provenance.md),
  [ADR 0006](0006-run-result-contract.md)).
- No backend types in the run result ([ADR 0006](0006-run-result-contract.md)).
- Pass the causality contract test through Run, parametrized over the fill
  conventions the backend declares ([ADR 0007](0007-validation-approach.md)).

## Consequences

- A backend swap is protected by the obligations above, not by intent, and the Engine
  interface carries nothing only the native backend needs.
- Layer boundaries will be enforced by import-linter contracts in `pyproject.toml`, which
  are also the single source of a generated `docs/architecture.md` with a Mermaid
  diagram, checked in continuous integration
  ([#49](https://github.com/alphachain-trading/windtunnel/issues/49), before the first
  code PR of Stage 1). Once the contracts exist they enforce this ADR; a boundary change
  touches this ADR and the contracts in the same PR.
- One rule covers every component kind, enforced by at least two kinds of contracts: the
  framework never imports `windtunnel.components`, and each component kind imports only
  its own interface and the kernel.
- The kernel holds no logic beyond the pure functions of the kernel row (canonical form,
  construction or validation of a kernel value type), so other shared behaviour (e.g. the
  reference price) lives in the layer that owns it. A kernel function outside that
  criterion needs an amendment of this ADR.
- Rules out: backends importing each other, the Engine importing a backend, Portfolio
  accounting or the Cost model knowing the Engine, and framework code importing
  component implementations.
- Open points, not decided here:
  - The refit schedule may become a component (import path plus parameters, like the
    components of ADR 0004). Trigger: a rule the strategy cannot express inside its
    refit, or a rule that must be swappable independently of the strategy. What such a
    rule may see stays open until then.
