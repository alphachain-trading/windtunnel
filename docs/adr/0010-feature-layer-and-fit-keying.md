# 0010. Feature layer and fit keying

## Status

Proposed

Date: 2026-12-12

Amended: 2026-12-16 ([#319](https://github.com/alphachain-trading/windtunnel/issues/319)):
the `hedge` fit of a pair is identified by its pair and its fit ID; the fitted state holds
one `hedge` fit per pair the strategy may open intents on.

Amended: 2026-12-19 ([#396](https://github.com/alphachain-trading/windtunnel/issues/396)):
in a strategy with sectors, the `factor_model` and `pair_selection` fits of a sector are
identified by their sector and their fit ID, the fitted state holds one of each per
sector, and each sector adopts or keeps its fits on its own.

## Context

The pair strategies compute their derived series inline: `PairsTrading` and
`ResidualPairsTrading` build total-return indices, residual returns, the level fit, the
spread and its z-score in their own `refit` and `decide`, partly through the shared
library modules `factor_model` and `pair_signal`. The next steps need these series as
reusable building blocks: entry conditions that consume them
([#297](https://github.com/alphachain-trading/windtunnel/issues/297)), a filter such as
d|z| that needs a series of z-scores under one frozen fit, and later several fits of one
pair alive at once (cohorts,
[#239](https://github.com/alphachain-trading/windtunnel/issues/239)).
Two places already compute the same decay weights
([#291](https://github.com/alphachain-trading/windtunnel/issues/291)).

What is expensive to change later is where these series live, how a series under a fit
is keyed, and what causality means for it. Prior art checked: Zipline Pipeline (series
computed by the framework per session, attached to the algorithm), LEAN alpha models with
their indicators and the insights they emit, NautilusTrader indicators (owned and wired up
by the strategy in code).

Facts from the code that this ADR builds on:

- The refit schedule is already outside the strategy: a required field of the strategy
  entry, evaluated by the Engine ([ADR 0001](/docs/adr/0001-causality-contract.md),
  [ADR 0004](/docs/adr/0004-run-config-and-provenance.md)). The strategy computes the fit
  and decides whether to adopt it.
- A fit's identity today is its refit session: the strategy reference of an `open`, the
  cooldown and the trace field `signal.fit_session` carry it.
- A residual-pair refit is adopted only if the factor fit and the level fit are both
  valid.
- Values under a fit are not point-in-time per session: cumulative residual returns are
  anchored backwards from the factor window's last session, and a rolling z-score uses a
  hedge ratio fitted after the window's earlier sessions.
- Intents, fates and fills are recorded in the audit trail, which is always stored and
  is part of the run result ([ADR 0003](/docs/adr/0003-decision-pipeline.md),
  [ADR 0006](/docs/adr/0006-run-result-contract.md)); trace records are diagnostics of a
  component, stored only for the selected kinds
  ([ADR 0005](/docs/adr/0005-strategy-interface.md), Trace).

This ADR covers the deferred grillings
[#279](https://github.com/alphachain-trading/windtunnel/issues/279) (the factor model as
its own layer, including its derived-dataset ID, which becomes the deferred feature
caching) and [#205](https://github.com/alphachain-trading/windtunnel/issues/205)
(composable inputs, indicators and signals); both were closed as not planned in its
favour. Where the body of #295 differs from this ADR (refit schedule, causality per
session, path-dependent records in the trace), the decision comments on #295 hold.
Terms are used as defined in [GLOSSARY.md](/GLOSSARY.md); Feature, Fit, Fitted state and
Fit ID are new with this ADR. Decided in
[#295](https://github.com/alphachain-trading/windtunnel/issues/295).

## Rejected options

- Features computed by the framework and handed to the strategy (Zipline Pipeline):
  changes the Strategy interface and the run config for computation that no second
  consumer shares yet; judgement. Reopen: a consumer outside a strategy needs a feature,
  or shared computation dominates runtime.
- The refit session alone as fit ID (`fit-<refit session>`): two fits of one strategy
  adopted on the same session (factor and hedge) would share it; judgement. Reopen: none.
- A sequential fit ID (`fit-<n>`): not comparable across the runs of a sweep and shifts
  when an earlier refit becomes invalid; judgement. Reopen: none.
- A fit-based feature keyed by the tuple of all fit IDs of its chain: the key, and every
  signature, grows with the chain; judgement. Reopen: none.
- Carried incremental feature state, updated per bar (NautilusTrader indicators): an
  optimisation without a measurement (CODING_STANDARDS.md rule 8); judgement. Reopen: the
  profile of [#125](https://github.com/alphachain-trading/windtunnel/issues/125) shows
  feature recomputation dominating runtime.

## Decision

**Layers.** Snapshot → data view → features → signals → intents. A strategy consumes
features and turns them into signals and intents; it does not compute features inline.

**Features are library functions.** We will implement features as pure, deterministic
functions in `windtunnel.components.strategy.features`, part of the strategy library next
to `pair_signal` and `factor_model`. Strategies call them on their own data view and
fitted state and compose them explicitly in code. The code is shared; the computation is
not, so two strategies on the same factor model compute it twice. The Strategy interface
(ADR 0005), the run config (ADR 0004) and the import contracts of
[ADR 0008](/docs/adr/0008-architecture.md) stay unchanged; only strategies import
features. A feature function returns arrays aligned to the data view's sessions plus a
validity mask, as the pair signal's `levels_of` does; there is no series type.

**Determinism.** A feature's output depends only on the data view, its parameters and,
if fit-based, the fitted state. The data view follows from the snapshot ID and the
decision time.

**Two classes of features.**

- A fit-free feature (total-return index, returns) is keyed by (instrument, t). Its
  value at session t uses only data at or before t and never changes with later data.
- A fit-based feature (residual returns, cumulative residual returns, hedge ratio,
  spread, rolling or exponentially weighted moments, z-score) is keyed by (instrument or
  pair, fit ID, t). Its value at t under a fit with refit session s uses data up to
  max(t, s) and is visible only at decision times at or after max(t, s). Values for
  t < s are in-sample values under that fit. A parameter of a fit (e.g. the hedge ratio)
  is also a fit-based feature, constant in t under one fit ID, so a later time-varying
  estimator replaces the feature function without changing its consumers.

**Causality.** The guarantee is ADR 0001's information set, unchanged: everything a
decision at d uses depends only on data at or before d. ADR 0001's contract test guards
it through Run; there is no new runtime check. Features are recomputed from the data view
at every decision, without carried state; a filter that needs a series of z-scores under
one fit gets it from the same function.

**Refit and fit IDs.** The Engine calls `refit` on the sessions of the strategy entry's
refit schedule, as before; the strategy calls the fit-based feature functions there.

- Each adopted fit gets its own fit ID, `<fit name>-<refit session>`, e.g.
  `factor_model-2026-03-31`; the fit name is the fit's parameter group. It is unique
  within a strategy, since a refit runs at most once per session (ADR 0001), except that
  the `hedge` fit of a pair, one per pair the strategy may open intents on, is unique only
  within its pair and is identified by (pair, fit ID), its pair entering trace records as
  ordinary fields (Trace); likewise the `factor_model` and `pair_selection` fits of a
  sector, one per sector, are unique only within their sector and identified by (sector, fit
  ID), the sector following from the run config. A refit that keeps the previous fit issues
  none; its `fit` trace record with `valid` False stays.
- A fit-based feature is keyed by the fit ID of the last fit it depends on. While a
  strategy has one refit schedule, a fit shares its refit session with the fits it was
  fitted on, so their fit IDs follow from its own and no fit records them. Precedent for
  the ID format: none (it names the identity the code already uses, the refit session).
- A new fit invalidates the fits fitted on it: they are refit at the same refit, or the
  new fit is not adopted. A downstream fit is therefore refit at least as often as the
  fits it depends on. Adoption stays joint, as today; in a strategy with sectors it is joint
  within each sector, and sectors adopt or keep their fits independently.
- The fitted state is the set of current fits, one per fit name and, for the `hedge` fit,
  one per pair the strategy may open intents on, and, in a strategy with sectors, for the
  `factor_model` and `pair_selection` fits, one per sector. An intent keeps the fitted
  state of its entry. The refit session stays an attribute of each fit.

Keying by fit ID names a distinction the code already makes: after a refit while an
intent is open, the z-score is computed at one session under the intent's fit and under
the current fit (`signal.exit_z_score`, `signal.z_score`). Today only the first drives a
decision; with several intents per pair (#239) both would.

**Boundary to the Decision pipeline.** The Decision pipeline sees only intents (ADR 0003
unchanged). A feature value leaves a strategy only through the strategy reference of an
`open` or through trace records. Portfolio construction and the Risk manager do not
consume features; one that needs a feature meets the reopen trigger of the first rejected
option. Then the features module moves to a place every component kind may import (an
amendment of ADR 0008), and features computed by the framework get their own ADR.

**Trace.** Feature values are traced by the strategy that computes them, as its own
declared trace kinds (ADR 0005 unchanged). A feature module may export a trace kind (name,
schema and record builder) that the calling strategy declares and writes, as `pair_signal`
does with `fit` and `signal`. Collection, checking and storage stay as they are, bundled
per strategy (ADR 0006). A trace record keeps its key (strategy ID, trace kind, session,
intent ID); a feature's key enters as ordinary fields, `instrument` and, for fit-based
values, `fit_id`; `trace_schema_version` does not change, since fields are per kind. Trace
kind names are free. Path-dependent records (intents, fates,
fills) stay in the audit trail; features are recomputable and need not be stored, and
storing them as trace records is optional.

## Deferred

No specs here; each item is built only at its trigger.

- Dependency-graph engine (evaluate Hamilton first): explicit wiring in code becomes
  error-prone or computations get duplicated.
- Feature caching keyed by snapshot ID, config hash and session: recomputation dominates
  runtime (sweeps, sector runs), shown by a profile (#125).
- Feature registry (config type name → class): new features should be added through
  config alone.
- Concurrent fits and cohorts, including refit schedules per fit and recording the fit
  IDs a fit was fitted on (precedent: MLflow parent runs, OpenLineage): parallel cohorts
  are implemented (#239), or a rule the strategy cannot express inside its refit (ADR
  0008, open point on the refit schedule).
- Results / Artifacts / Trace redesign, including trace records from components other
  than strategies: its own grilling, after this ADR; at the latest when the first
  component outside a strategy needs diagnostics.

## Consequences

- [#296](https://github.com/alphachain-trading/windtunnel/issues/296) moves the existing
  computations into `windtunnel.components.strategy.features` without behaviour change;
  the exponentially weighted moments become one shared feature function, which settles
  [#291](https://github.com/alphachain-trading/windtunnel/issues/291) (owner, in the
  session on #295).
  It threads fit IDs through the code but adds no trace field, so trace output stays
  identical; trace fields carrying `fit_id` come with #297 or later.
- The public factor-model fit used by the demos stays a thin facade over the feature
  functions, as #296 asks.
- #297's entry conditions consume features. If its cost filter belongs in the Risk
  manager, that meets the reopen trigger above, and #297 revisits this ADR first.
- A fit's identity is visible and comparable across runs; the cooldown and the strategy
  reference keep using the refit session.
- Rules out: features computed inside a strategy class, features that read data after
  decision time, a fit-based value without a fit ID, and applying a downstream fit to the
  outputs of an upstream fit it was not fitted on.
