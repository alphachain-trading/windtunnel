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
   returns, a time stop. Demo: the StatArb pair strategy on V / MA with SPY and XLF from a yfinance
   snapshot, with its report.
2. **One sector, 10–50 instruments (probably two milestones).** Pairs selected within one sector,
   several spread positions at once with sizing and Risk manager limits. Demo: a run over one
   sector with its report.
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
  `windtunnel.components.strategy` without a component path: the total-return index
  (`total_return`); the pair signal (`pair_signal`: level-space fit, z-score, frozen fit per
  intent, and the decision flow with the unwind policy and the exits); the exits (`exits`: time
  stop with cooldown; a new exit is a new `kind`, D3 on #189).
- The StatArb pair strategy's own building block: the factor model, module `factor_model`
  without a component path (weighted least squares with decay, log returns of the total-return
  index, one validity mask, multi-session returns over gaps). It becomes shared only when a
  second strategy needs it (D4 on #18; the constraint from
  [#4](https://github.com/alphachain-trading/windtunnel/issues/4), quoted on #19).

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
- The StatArb pair strategy with the factor model follows; its known answer, perturb-the-future
  and demo follow it, and the demo closes M2.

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

## Out of scope in M2

A comparison with Pairs trading (D2 on #19); risk-free, an expanding window, PCA, a regression
without constant (D4 on #19); Δt weighting of multi-session returns (D11 on #19; trigger: the
data-quality warning of [#165](https://github.com/alphachain-trading/windtunnel/issues/165)
reports gaps for a leg or a factor in a StatArb run's slice); price returns as a parameter (D3 on
#19); filters before the signal (D5 on #19); pair selection (D1 on #19); groups (D6 on #19);
parallel positions (D6 on #189); stop-loss
([#190](https://github.com/alphachain-trading/windtunnel/issues/190)); the exit reason in the run
result ([#188](https://github.com/alphachain-trading/windtunnel/issues/188), D10 on #189); a third
golden run (D7 on #19).
