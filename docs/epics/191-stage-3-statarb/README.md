# Stage 3: StatArb

Epic: [#191](https://github.com/alphachain-trading/windtunnel/issues/191). Cut decided in
[#19](https://github.com/alphachain-trading/windtunnel/issues/19), exits in
[#189](https://github.com/alphachain-trading/windtunnel/issues/189). Status lives on GitHub; this
brief holds the goal, the steps, the module structure, the order rationale GitHub cannot show, the
validation and links to the decisions. Decision text is linked, not copied. The issues of the
current milestone are the epic's sub-issues with that milestone.

## Goal

Stage 3 of [map #3](https://github.com/alphachain-trading/windtunnel/issues/3): StatArb, from a
tracer bullet of the factor model on one pair to a clean rebuild of the legacy StatArb, each step
ending in a demo on real data. Pairs trading stays a standalone strategy (D1 on
[#18](https://github.com/alphachain-trading/windtunnel/issues/18)).

## Steps

One milestone per step; only the current one has issues (D9 on #19).

1. **M2: one pair on residual returns.** A tracer bullet of the factor model from snapshot to
   report: one pair, its legs' residual returns against a market and a sector factor, total
   returns, a time stop, and configurable estimation steps (factor model, hedge, z-score
   statistics). Demo: the StatArb pair strategy on V / MA with SPY and XLF from a yfinance
   snapshot, with its report.
2. **One sector, 10–50 instruments (probably two milestones).** Pairs selected within one sector,
   several spread positions at once with sizing and Risk manager limits. Demo: a run over one
   sector with its report.
   First of the two expected milestones: [M5: One sector, several pairs](https://github.com/alphachain-trading/windtunnel/milestone/5).
3. **Several sectors in parallel.** Groups with their own sector factor in one run. Demo: a run
   over several sectors with its report.
4. **Clean rebuild of the legacy StatArb.** The building blocks of statarb_sim worth keeping
   ([research note](/docs/research/statarb-building-blocks.md)), rebuilt on windtunnel's contracts;
   nothing has to match its output. Demo: the rebuilt StatArb on a multi-sector snapshot with its
   report.

## Module structure

This section answers [ADR 0008](/docs/adr/0008-architecture.md), "StatArb's module structure"
(D12 on #19).

- Strategies in `windtunnel.components.strategy`: Pairs trading (module `pairs_trading`) and the
  StatArb pair strategy `ResidualPairsTrading` (module `residual_pairs_trading`).
- Shared building blocks, plain library code the strategies call
  ([ADR 0005](/docs/adr/0005-strategy-interface.md)), each a module of
  `windtunnel.components.strategy` without a component path: the feature functions
  (`features`, [ADR 0010](/docs/adr/0010-feature-layer-and-fit-keying.md): total-return
  index, validity mask, log total-return index, level fit (hedge ratio, mean, standard
  deviation), spread, rolling and exponentially weighted moments, z-score; fits with fit
  IDs); the pair signal (`pair_signal`: the parameter groups `hedge` and `z_score`, the
  z-score composed per kind from the feature functions (frozen at the refit, rolling or
  exponentially weighted), frozen fit per intent, and the decision flow with the unwind
  policy and the exits); the pair selection (`pair_selection`: the parameter group
  `pair_selection` with its kinds `"fixed"` and `"engle_granger"` and the selection rule over
  the Engle-Granger tests of `features`, #318); the exits (`exits`: time
  stop with cooldown; a new exit is a new `kind`, D3 on #189).
- The factor model: its parameter group in module `factor_model`; its fit (weighted least
  squares with decay), the log returns of the total-return index (one validity mask,
  multi-session returns over gaps) and the residual returns are feature functions in
  `features` ([ADR 0010](/docs/adr/0010-feature-layer-and-fit-keying.md): "The code is
  shared; the computation is not"; #296), which supersedes D12's "own building block" for the
  code location; so far only `ResidualPairsTrading` uses them.

## Order

The order is given by the native blocked-by relations; GitHub is authoritative. Rationale not
visible there (D10 on #19):

- The total-return index and then the time stop with cooldown go into Pairs trading first: both
  change its results.
- The perturb-the-future test ([#164](https://github.com/alphachain-trading/windtunnel/issues/164))
  and the golden run `stage2` ([#166](https://github.com/alphachain-trading/windtunnel/issues/166))
  of epic [#160](https://github.com/alphachain-trading/windtunnel/issues/160) follow, revised by
  comment, so the reference covers both without a second regeneration.
- The extraction of the shared pair signal from Pairs trading is a behavior-preserving refactor
  of its own, run under the protection of #164 and #166, so that a refactor and a new model are
  reviewed apart.
- The StatArb pair strategy with the factor model follows, then its known answer and
  perturb-the-future.
- The estimation steps then become configurable
  ([#212](https://github.com/alphachain-trading/windtunnel/issues/212)): first the parameter
  groups with today's behaviour as `frozen`
  ([#213](https://github.com/alphachain-trading/windtunnel/issues/213)), a restatement reviewed
  apart that keeps every result and the fingerprint of `stage2`; then the hedge's own window
  ([#214](https://github.com/alphachain-trading/windtunnel/issues/214)); then the rolling and
  exponentially weighted z-score statistics
  ([#215](https://github.com/alphachain-trading/windtunnel/issues/215)), which build on the
  hedge's bounds.
- The demo follows them, so it shows the intended signal (D11 on #212), and closes M2.

## Validation (M2)

| Evidence | Covers |
|---|---|
| Hand cases through Run: a dividend in the window, after the refit, over a gap; no dividends gives the closes | total-return index (D7 on #19) |
| Hand cases through Run: holding length, cooldown `none` and `until_refit`, an unwinding intent is not stopped | time stop (D7 on #189) |
| Golden run `stage2` with a dividend and a time stop | Pairs trading regression |
| Perturb the future of Pairs trading | its frozen fit |
| Existing tests, golden run and demo fingerprint unchanged, with mutation probes | the extraction of the shared pair signal |
| Hand cases through Run: exact loadings, decay by calendar session, gaps, frozen model | factor model (D13 on #19) |
| Known answer: the residual spread's hedge ratio, tolerance by Monte Carlo ([ADR 0007](/docs/adr/0007-validation-approach.md)) | factor model and signal (D7, D13 on #19) |
| Perturb the future with factors and dividends | the StatArb pair strategy's fitted state (D7 on #19) |
| Existing tests, golden run `stage2` fingerprint and demo fingerprint unchanged under parameter groups, with mutation probes | the parameter groups (#212, [#213](https://github.com/alphachain-trading/windtunnel/issues/213)) |
| Hand cases through Run: a hedge window shorter than the factor window, its minimum observations, the factor model's count of returns, the bound D9, minimum history | the hedge's own window (#212, [#214](https://github.com/alphachain-trading/windtunnel/issues/214)) |
| Hand cases through Run: rolling and exponentially weighted statistics, gaps, too few levels, a constant spread, a window before the factor window; perturb the future per kind | z-score statistics (#212, [#215](https://github.com/alphachain-trading/windtunnel/issues/215)) |

No third golden run in M2 (D7 on #19). A yfinance run is a demo, not a test.

## Decisions

On #19: D1 in the
[comment on M1](https://github.com/alphachain-trading/windtunnel/issues/19#issuecomment-7269876999),
D2–D8 in the
[scope decisions](https://github.com/alphachain-trading/windtunnel/issues/19#issuecomment-7275014433)
and D9–D14 in the
[cut decisions](https://github.com/alphachain-trading/windtunnel/issues/19#issuecomment-7275928419):
scope of M2 (D2), returns (D3), residual model, called factor model (D4, D14), signal (D5),
instruments and snapshot (D6), validation (D7), order (D8), epic and milestones (D9), cut of M2
(D10), gaps (D11), shared building blocks (D12), validation of the factor model (D13), terms (D14).

On #189: D1–D7 in the
[scope decisions](https://github.com/alphachain-trading/windtunnel/issues/189#issuecomment-7275014784)
and D8–D10 in the
[cut decisions](https://github.com/alphachain-trading/windtunnel/issues/189#issuecomment-7275928893):
exits in M2 (D1), time stop only (D2), `exits` (D3), cooldown (D4), placement (D5), no parallel
positions (D6), validation (D7), counting (D8), evaluation order (D9), exit reason (D10).

On [#212](https://github.com/alphachain-trading/windtunnel/issues/212): D1–D11 in the
[decisions](https://github.com/alphachain-trading/windtunnel/issues/212#issuecomment-7314536730)
and D12–D22 in the
[proposal decisions](https://github.com/alphachain-trading/windtunnel/issues/212#issuecomment-7315334704):
structure (D1), names (D2), factor model (D3), hedge (D4), z-score statistics (D5), windows
(D6), open position (D7), units (D8), constraints (D9), PairsTrading (D10), scope (D11), the
weighted standard deviation (D12), gaps (D13), levels and minimum history (D14), no z-score
(D15), strategy reference (D16), `factors` (D17), the restatement of the hedge window (D18),
bounds (D19), refit validity (D20), the cap on |z| (D21), golden update reason (D22).

## Out of scope in M2

A comparison with Pairs trading (D2 on #19); risk-free, an expanding window, PCA, a regression
without constant (D4 on #19); Δt weighting of multi-session returns (D11 on #19; trigger: the
data-quality warning of [#165](https://github.com/alphachain-trading/windtunnel/issues/165)
reports gaps for a leg or a factor in a StatArb run's slice); price returns as a parameter (D3 on
#19); filters before the signal (D5 on #19); pair selection (D1 on #19); groups (D6 on #19);
parallel positions (D6 on #189); stop-loss
([#190](https://github.com/alphachain-trading/windtunnel/issues/190)); the exit reason in the run
result ([#188](https://github.com/alphachain-trading/windtunnel/issues/188), D10 on #189); a third
golden run (D7 on #19); a PCA or weighted hedge (D4 on #212); further z-score kinds, e.g. several
windows combined as in the legacy (D5 on #212).
