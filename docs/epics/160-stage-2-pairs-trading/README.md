# Stage 2: pairs trading

Epic: [#160](https://github.com/alphachain-trading/windtunnel/issues/160). Cut decided in
[#18](https://github.com/alphachain-trading/windtunnel/issues/18). Status lives on
GitHub; this brief holds the goal, the cut, the order rationale GitHub cannot show, the
validation and links to the decisions. Decision text is linked, not copied.

## Goal

Stage 2 of [map #3](https://github.com/alphachain-trading/windtunnel/issues/3): one pair,
weekly refit, daily trading. A built-in strategy Pairs trading
(`windtunnel.components.strategy:PairsTrading`) trades one pair fixed in the run config,
refits its hedge ratio in level space and trades on the z-score of the spread (D1 on
[#18](https://github.com/alphachain-trading/windtunnel/issues/18)). It is a standalone
strategy, not the first slice of StatArb; StatArb is Stage 3
([#19](https://github.com/alphachain-trading/windtunnel/issues/19)). Every issue widens
one aspect and is tested through Run ([ADR 0007](/docs/adr/0007-validation-approach.md)).

## Cut

| Issue | Widens |
|---|---|
| [#104 Shared validation of component parameters](https://github.com/alphachain-trading/windtunnel/issues/104) | shared parameter parsing; interface member lists against the Protocols |
| [#161 Stage 2: pairs trading refit and z-score entry and exit](https://github.com/alphachain-trading/windtunnel/issues/161) | the strategy: refit, z-score, entry and exit, hand-verifiable cases |
| [#162 Stage 2: pairs trading unwind on a one-sided fill](https://github.com/alphachain-trading/windtunnel/issues/162) | leg risk: the unwind policy |
| [#96 Initial refit at the first session of the period](https://github.com/alphachain-trading/windtunnel/issues/96) | the Engine's refit call |
| [#163 Stage 2: known answer, hedge-ratio recovery on a synthetic pair](https://github.com/alphachain-trading/windtunnel/issues/163) | validation: known answer |
| [#164 Stage 2: perturb the future of a refit](https://github.com/alphachain-trading/windtunnel/issues/164) | validation: refit state against later data |
| [#165 Run fails on data-quality findings](https://github.com/alphachain-trading/windtunnel/issues/165) | Run's checks before the first step |
| [#166 Stage 2: golden run stage2](https://github.com/alphachain-trading/windtunnel/issues/166) | a second golden run; golden scripts per name |
| [#167 Stage 2: pairs trading demo on a yfinance snapshot](https://github.com/alphachain-trading/windtunnel/issues/167) | a run on real data, as a demo |

## Order

The order is given by the native blocked-by relations between the sub-issues of
[#160](https://github.com/alphachain-trading/windtunnel/issues/160); GitHub is
authoritative. Rationale not visible there:

- [#104](https://github.com/alphachain-trading/windtunnel/issues/104) comes first (D4), so
  the strategy's parameters are validated by the shared helper from the start.
- [#96](https://github.com/alphachain-trading/windtunnel/issues/96) follows the strategy,
  because the strategy is the first one with fitted state.
- The golden run waits for every issue that changes the strategy's results, so its
  reference does not churn.
- The demo waits for the data-quality check, because it is the first run on real data.

## Decisions

D1–D7 in the [scope decisions](https://github.com/alphachain-trading/windtunnel/issues/18#issuecomment-7215809874)
and D8–D14 in the
[plan decisions](https://github.com/alphachain-trading/windtunnel/issues/18#issuecomment-7216287987)
on #18: scope (D1), the StatArb trigger on [#75](https://github.com/alphachain-trading/windtunnel/issues/75) (D2), validation (D3), due triggers (D4),
the map rule for Stage 2 (D5), glossary (D6), order against #19 (D7), the open position's
fitted state (D8), unwind policy (D9), missing data (D10), direction (D11), standard
deviation (D12), initial refit (D13) and the data-quality slice (D14).

## Validation

D3 on #18, mapped to the issue that delivers each test:

| Evidence | Issue |
|---|---|
| (a) Known answer: the refit recovers β on a synthetic pair with an Ornstein-Uhlenbeck (OU) spread; generator parameters and tolerance derivation in the issue | #163 |
| (b) Hand-verifiable cases: entry and exit sessions, leg weights | #161 (unwind cases: #162) |
| (c) Perturb the future: data after a refit session leaves its fitted state unchanged; complements the causality contract test | #164 |
| (d) Golden run `stage2` on a committed synthetic snapshot | #166 |

Pairs trading reads only through the data view, whose causality the causality contract
test of [ADR 0007](/docs/adr/0007-validation-approach.md) covers with the Probe strategy;
#164 adds the check specific to fitted state. No third-party data enters the repository. A
run on a yfinance snapshot is a demo (#167), not a test.

## Out of scope

Out of scope in Stage 2: pair selection, residual model, proxies (sector, market,
risk-free), cointegration or ADF gates (D1), re-hedging an open position (D8), stop-loss
(D11). StatArb (groups, residuals, proxies, selection) is Stage 3
([#19](https://github.com/alphachain-trading/windtunnel/issues/19)). Profiling
([#125](https://github.com/alphachain-trading/windtunnel/issues/125)) follows Stage 2 in
the Experiments epic. The shared fill/count helper waits for a second strategy that needs
it (D4).
