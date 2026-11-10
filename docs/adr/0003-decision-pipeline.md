# 0003. Decision pipeline

## Status

Proposed

Date: 2026-11-10

## Context

[#7](https://github.com/alphachain-trading/windtunnel/issues/7) asks where sizing,
limits and stops sit between a strategy's decision and its orders.
[#4](https://github.com/alphachain-trading/windtunnel/issues/4) left this open with two
constraints: risk management depends on no backend types, and it may read the immutable
portfolio view. Portfolio accounting nets positions per instrument, so composite
holdings (spreads) are known only to the strategy.

The model is a prop firm, with QuantConnect LEAN's Algorithm Framework as the
conceptual reference, not as a backend: strategy, portfolio construction, risk
management and execution are separate steps. LEAN nets everything into one absolute
target per instrument. That loses the link from an order to the intent behind it, which
windtunnel needs to reconstruct each spread position's history. An OMS handles the
same problem for block orders with allocations.

The legacy statarb_sim already separates proposal, sizing and approval, but its risk
checks ignore real leg weights
([StatArb building blocks](../research/statarb-building-blocks.md), items 41 to 47).

The decision touches the Engine and every backend, the Strategy interface
([#9](https://github.com/alphachain-trading/windtunnel/issues/9)), the run definition
([#8](https://github.com/alphachain-trading/windtunnel/issues/8)), the run result
([#10](https://github.com/alphachain-trading/windtunnel/issues/10)), Portfolio
accounting and [ADR 0001](0001-causality-contract.md)'s step order. Terms are used as
defined in [GLOSSARY.md](../../GLOSSARY.md).

## Decision

**Pipeline.** At each decision time the path from strategy to Engine is:

Strategy → intents → Portfolio construction → proposed orders (per intent, signed
quantity per leg) → Risk manager (per intent: pass, scale or veto) → netting →
allocations and orders (at most one order per instrument) → Engine.

Signals stay inside the strategy; the framework never sees them. A strategy emits
intents only, never orders or proposed orders.

**Intents.** An intent is an entry or an exit. An entry names its legs as instruments
with signed weights and no quantity; an exit names signed quantities per leg, which the
strategy knows from its allocation outcomes. Each intent carries a strategy ID, an
intent ID and an optional strategy reference (e.g. a spread position ID) that the
framework records but does not interpret. The pair (strategy ID, intent ID) is unique
within a run, because strategies cannot coordinate IDs; Run fails on a repeat. Only
entries and exits exist.

**Placement.** Portfolio construction and the Risk manager are pluggable like the
Strategy: each is an interface in the framework, and implementations live outside it,
in a package next to the strategies. Both are pure and depend only on the Strategy
interface types (intents), the portfolio view and the data view; never on the Engine,
a backend or a concrete strategy. Run puts strategy, Portfolio construction, Risk
manager and netting together into the decision pipeline and hands it to the Engine.
The Engine calls it at decision time and receives orders; it knows no intents, only
orders with order IDs. A backend adapter wraps the pipeline, not the bare strategy. The
#4 seam ("orders in") is unchanged.

**Responsibilities.** Portfolio construction decides how much. It is the only place
where quantities are created and knows nothing about limits. Exits pass through it
unsized. It rejects an entry it cannot size (e.g. no price for a leg) with a recorded
reason. The Risk manager decides whether and at most how much. It sees all proposed
orders of the decision at once, grouped by intent, plus the portfolio view and the data
view at decision time; ADR 0001 guarantees there are no open orders then. It processes
exits first, then entries in the order the strategies emitted them. It returns one
decision per intent: pass, scale with a factor in (0, 1) and a reason, or veto with a
reason. It never increases a quantity, flips a direction or changes legs, and never
scales or vetoes an exit; its output is always at most its input. A scale or veto
applies to all legs of an intent together.

**Scaling and rounding.** The pipeline applies a scale factor to the proposed
quantities and rounds each leg toward zero to whole shares. If any leg becomes zero,
the intent is vetoed with a recorded reason. Rounding happens in this one place, and
nothing flows back into Portfolio construction.

**Several strategies.** A run has one strategy for now, but nothing assumes it:
Portfolio construction, the Risk manager, netting and the audit trail key by (strategy
ID, intent ID).

**Netting.** Netting is a fixed, deterministic framework step after the Risk manager,
not pluggable. Positions after trading are the same with or without netting; only
orders and costs differ, so per-intent risk decisions stay valid. Per instrument, the
legs of all approved intents become allocations (strategy ID, intent ID, signed
quantity). The offsetting part of opposite allocations is an internal cross; only the
net remainder becomes an order, carrying its market allocations. An intent's leg on one
instrument has at most one crossed and one market allocation. On the larger side the
crossed quantity is shared pro rata by quantity in whole shares, with the remainder
handed out one share at a time in the processing order (exits first, then emission
order). An instrument whose allocations cancel out completely sends no order.

Example: X sells 100 A; Y and Z each buy 60 A. X has 100 crossed; Y and Z each have 50
crossed and 10 market; one order buys 20 A.

**Reference price.** One pure function, reference price (instrument, fill slot, fill
convention, data view), returns the price field that the fill convention of ADR 0001
selects at the fill slot. It is the only interpretation of the fill convention: the
native backend uses it for fill prices before slippage, and internal crosses settle at
it.

**Internal crosses.** A cross is resolved in step 1 of the session that holds its fill
slot (ADR 0001), when that price is known under every fill convention, by the
bookkeeping module, at the reference price with no commission and no slippage. If the
price is missing, the crossed allocations expire. A cross's outcome depends only on the
reference price; the market part's outcome is whatever the Engine reports for the net
order. Both are independent per allocation, so no backend needs special handling.
Portfolio accounting never books crosses, because they change no position and no cash;
it books only the Engine's fills of net orders.

**Fills of net orders.** A fill goes to the order's market allocations in full;
commission is shared pro rata by quantity, rounded to the cent, with the last
allocation taking the difference so the shares add up exactly. An expired order
expires all its market allocations.

**Money.** Monetary amounts (price times quantity, commission, cash, commission shares)
are `Decimal`, not float, so the remainder rules add up exactly.

**Bookkeeping.** In normal mode, not only in trace mode, a bookkeeping module outside
the Engine, like Portfolio accounting, keeps the blotter (all orders with their fills
and expiries) and the audit trail (each intent's fate). The pipeline feeds it intent
fates, proposed orders, allocations and crosses; the Engine feeds it orders, fills and
expiries by order ID only. The mapping order → allocation → intent lives there. The
audit chain is intent → proposed order → allocation (crossed or market) → order → fill
or expiry. Run puts the blotter and the audit trail into the run result.

**Feedback to the strategy.** At its next decision time, through the same channel as
fills and expiries (ADR 0001), the strategy receives per intent its fate (passed,
scaled with factor and reason, vetoed with reason, or rejected as unsizable) and per
allocation its outcome: filled (quantity, price, commission share, crossed or market)
or expired. This attributes trading PnL (fills, crosses, commission) per spread
position. Mark-to-market items (borrow, dividends) arise on the net position per
instrument and are not attributed to intents.

**Stops.** Stops per spread position (stop-loss, time stop) belong to the strategy,
which emits an exit intent. Portfolio-level stops belong to the Risk manager later.

**Step order.** The pipeline runs inside step 3 of ADR 0001, right after the daily
decision; its orders are what step 4 queues. A refit produces no intents.

**Stage 1.** Stage 1 ships exactly one implementation of each interface: EqualSize and
PassThrough. EqualSize gives every entry intent the same gross notional N, its only
parameter: leg quantity = N · wᵢ / Σ|w| / close of the leg at decision time, rounded
toward zero to whole shares; a leg without that close makes the entry unsizable.
PassThrough passes every intent and records it. Netting, allocations, internal crosses,
the blotter and the audit trail are also Stage 1.

## Consequences

- Each order traces back to the intents behind it, and a spread position's history can
  be rebuilt from the audit trail, while the Engine and backends stay free of intents.
- Sizing and limits are swappable per run and comparable like strategies; a run's
  result says which models produced it.
- Netting saves orders and costs from the start; per-intent risk decisions are
  unaffected.
- The fill convention has one interpretation, shared by the native backend and the
  crosses.
- Required test: a synthetic case with opposite intents on the same instrument in the
  same decision, with hand-checked quantities, prices and costs per intent.
- Constraints: the run definition names the Portfolio construction and Risk manager
  implementations with their parameters and no defaults (#8). The Strategy interface
  takes intents as the strategy's output contract from here; #9 specifies only its input
  side and the feedback channel (#9). The run result contains the blotter, the audit
  trail and the models used with their parameters, with monetary amounts as `Decimal`
  (#10). Portfolio accounting keeps monetary amounts as `Decimal`.
- Rules out: strategies sending orders or quantities for entries, a Risk manager that
  enlarges or reshapes an intent, partial vetoes of an intent's legs, and the Engine
  knowing intents.
- Open points, not decided here: gross and net exposure caps; per-instrument limits
  with real leg weights; position count caps; group or sector exposure; correlation and
  dependency checks; a drawdown kill switch, which needs a Risk manager that creates
  exits; volatility sizing; adjust intents (e.g. re-hedging after a refit); capital
  allocation across several strategies; allocation of partial fills (pro rata is the
  default candidate, relevant only once volume limits exist); attribution of
  mark-to-market items (borrow, dividends) to intents; the float/Decimal boundary:
  where snapshot prices (float in Parquet) become `Decimal`, and with which precision
  and rounding.
