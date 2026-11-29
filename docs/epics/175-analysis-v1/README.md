# Analysis v1

Epic: [#175](https://github.com/alphachain-trading/windtunnel/issues/175). Cut decided in
[#174](https://github.com/alphachain-trading/windtunnel/issues/174). Status lives on
GitHub; this brief holds the goal, the cut, the order rationale GitHub cannot show, the
validation and links to the decisions. Decision text is linked, not copied.

## Goal

Milestone M1 (D1 on [#174](https://github.com/alphachain-trading/windtunnel/issues/174)):
one demo runs end to end, yfinance snapshot → `PairsTrading` run → artifacts → HTML
report; a second run reports `reproduced`, and the report opens in a browser. M1 shows
that the pipeline is plausible on real data, not that the strategy is good. This epic
delivers the two analysis pieces; the demo is
[#167](https://github.com/alphachain-trading/windtunnel/issues/167) in epic
[#160](https://github.com/alphachain-trading/windtunnel/issues/160) (D3 c, D17 H7). Every issue
widens one aspect and is tested through its real entry point
([ADR 0007](/docs/adr/0007-validation-approach.md)).

## Cut

| Issue | Widens |
|---|---|
| [#176 Analysis v1: equity curve artifact](https://github.com/alphachain-trading/windtunnel/issues/176) | a new artifact kind: equity and daily return per session (`Decimal`) |
| [#177 Analysis v1: HTML report with QuantStats](https://github.com/alphachain-trading/windtunnel/issues/177) | a report of one run, in the optional extra `report` |
| [#167 M1: run A–Z demo, pairs trading on a yfinance snapshot with report](https://github.com/alphachain-trading/windtunnel/issues/167) (epic #160) | the run A–Z demo ends in the report; listed for orientation, not a sub-issue of this epic |

## Order

The order is given by the native blocked-by relations; GitHub is authoritative.
Rationale not visible there:

- [#176](https://github.com/alphachain-trading/windtunnel/issues/176) comes first, so the
  report reads a stored `Decimal` series and computes no returns of its own (D8, D10).
- [#177](https://github.com/alphachain-trading/windtunnel/issues/177) follows; it also
  changes the environment, so the golden run is regenerated for update reason 4 in its PR.
- [#167](https://github.com/alphachain-trading/windtunnel/issues/167) waits for the
  report (D10).
- The order of the M1 members in epic #160 (#162, #96, #165, with #163 in parallel)
  follows D10 and the native relations in #160.

## Decisions

D1–D10 in the [scope decisions](https://github.com/alphachain-trading/windtunnel/issues/174#issuecomment-7254083903)
and D11–D17 in the
[plan decisions](https://github.com/alphachain-trading/windtunnel/issues/174#issuecomment-7256444478)
on #174: goal (D1), milestone M1 (D2), cut (D3), library and #45 (D4), no stored metrics
v2 (D5), benchmark and risk-free rate (D6), the report as a derived view (D7), float
boundary (D8), warning filters (D9), order (D10), exact construction of the rounded return
(D11), equity at or below zero (D12), test separation criteria (D13), where the approved
ADR wording lands (D14), rules in ADRs, scope in issues (D15), the float claim and the
import contract (D16) and the remaining open questions (D17).

## Validation

| Evidence | Issue |
|---|---|
| Hand-derived equity and daily return through Run: the first session against the initial capital, cash-only and cumulative variants separated, rounding midpoints | #176 |
| Null returns where the previous equity is ≤ 0, run not failed | #176 |
| Schema pin of `equity_curve` v1 | #176 |
| Golden run `stage1` covers `equity_curve` (update reason 3) | #176 |
| The report is written under `reports/` without network, from the artifact's `Decimal` values converted once, with benchmark and risk-free rate passed explicitly, and leaves the run result and artifacts unchanged | #177 |
| The report refuses a run whose equity falls to or below zero | #177 |
| The run A–Z demo runs twice with the report (`reproduced`) | #167 |

## Out of scope

A benchmark (D6); stored performance metrics v2 and the choice of their library (D5, the
Experiments epic); PDF output (the browser's print); byte-deterministic reports (D17);
judging the strategy on the demo's results (D1); positions and transactions inputs for
libraries ([ADR 0006](/docs/adr/0006-run-result-contract.md), Library inputs);
liquidation on ruin ([#38](https://github.com/alphachain-trading/windtunnel/issues/38),
D12).
