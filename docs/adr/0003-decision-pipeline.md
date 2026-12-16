# 0003. Decision pipeline

## Status

Proposed

Date: 2026-11-10

Amended: 2026-11-11 ([#9](https://github.com/alphachain-trading/windtunnel/issues/9),
[ADR 0005](0005-strategy-interface.md)): intents as target states with an open, update
and close lifecycle; the Risk manager scales the target; allocation expiry defined.

Amended: 2026-11-15 ([#16](https://github.com/alphachain-trading/windtunnel/issues/16),
[ADR 0008](0008-architecture.md)): the bookkeeping module is named Order management.

Amended: 2026-11-15 ([#17](https://github.com/alphachain-trading/windtunnel/issues/17),
[ADR 0006](0006-run-result-contract.md)): the float/Decimal boundary is decided in
ADR 0006 and is no longer an open point.

Amended: 2026-11-21 ([#59](https://github.com/alphachain-trading/windtunnel/issues/59)): one record type per lifecycle; "reducing"
made precise; every leg with a nonzero weight gets a nonzero target; the pipeline guard;
Order management derives filled quantities and status; the scale factor enters at its
stored decimal form.

Amended: 2026-11-22 ([#60](https://github.com/alphachain-trading/windtunnel/issues/60)): the Engine passes each fill's
commission to Order management, which attributes it to the fill's allocations.

Amended: 2026-11-22 ([#61](https://github.com/alphachain-trading/windtunnel/issues/61)):
the Engine triggers the settlement of internal crosses and supplies the reference price;
crosses settle in the step 1 that settles their decision's net orders; crossed quantities
and commission lines are apportioned by the largest-remainder method.

Amended: 2026-12-02 ([#220](https://github.com/alphachain-trading/windtunnel/issues/220)):
a `close` carries an exit reason; the audit trail is kept whatever the trace selection.

Amended: 2026-12-13 ([#297](https://github.com/alphachain-trading/windtunnel/issues/297)):
Portfolio accounting is the only place that books commission; the cost estimate of
ADR 0005 computes it on hypothetical fills.

Amended: 2026-12-15 ([#113](https://github.com/alphachain-trading/windtunnel/issues/113)):
the Risk manager also sees the intent books of the run's strategies, by strategy ID,
at decision time.

Amended: 2026-12-16 ([#320](https://github.com/alphachain-trading/windtunnel/issues/320)):
a gross exposure cap and a per-intent cap are decided (Risk manager ExposureLimits) and
leave the open points; net exposure and position count caps stay open.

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
([#9](https://github.com/alphachain-trading/windtunnel/issues/9)), the run config
([#8](https://github.com/alphachain-trading/windtunnel/issues/8)), the run result
([#10](https://github.com/alphachain-trading/windtunnel/issues/10)), Portfolio
accounting and [ADR 0001](0001-causality-contract.md)'s step order. Terms are used as
defined in [GLOSSARY.md](../../GLOSSARY.md).

## Decision

**Pipeline.** At each decision time the path from strategy to Engine is:

Strategy → intents → Portfolio construction → proposed orders (per intent, signed
quantity per leg) → Risk manager (per intent: pass, scale or veto) → netting →
allocations and orders (at most one order per instrument) → Engine.

Signals stay inside the strategy; the framework never interprets them. A strategy emits
intents only, never orders or proposed orders.

**Intents.** An intent is the target state of a bundle of legs (a combo): legs as
instruments with signed relative weights and no quantity, plus a strength. The strategy
emits records of three types, one per lifecycle: an `open` starts an intent and carries
legs, strength and an optional strategy reference (e.g. a candidate ID) that the
framework records but does not interpret; an `update` restates its full target (legs,
weights and strength; legs may be added or dropped); a `close` ends it and carries the
intent ID and an exit reason but no legs, because the framework derives legs and
quantities from the intent's filled quantities. Every record carries an intent ID; the
framework adds the strategy ID. The pair (strategy ID, intent ID) identifies the intent
for its whole life. Strategies cannot coordinate IDs, so there is no globally unique
intent ID. Run fails on an `open` whose pair was already used in the run, on an `update`
or `close` of an intent that is not active, and on more than one record for one intent in
one decision. Details are in [ADR 0005](0005-strategy-interface.md).

**Placement.** Portfolio construction and the Risk manager are pluggable like the
Strategy: each is an interface in the framework, and implementations live outside it,
in a package next to the strategies. Both are pure and depend only on the Strategy
interface types (intents and their intent book), the portfolio view and the data view; never on the Engine,
a backend or a concrete strategy. Run puts strategy, Portfolio construction, Risk
manager and netting together into the decision pipeline and hands it to the Engine.
The Engine calls it at decision time and receives orders; it knows no intents, only
orders with order IDs. A backend adapter wraps the pipeline, not the bare strategy. The
#4 seam ("orders in") is unchanged.

**Responsibilities.** Portfolio construction decides how much. It is the only place
where quantities are created and knows nothing about limits. For an `open` or `update`
it sizes the target; the proposed order per leg is the target quantity minus the
intent's filled quantity (zero before an `open`). A `close` passes through it unsized;
its proposed order per leg is minus the filled quantity. It rejects an `open` or
`update` it cannot size (e.g. no price for a leg) with a recorded reason; a rejected
`update` leaves the intent's holdings unchanged. Every leg with a nonzero weight gets a
nonzero target; otherwise Portfolio construction rejects the `open` or `update` as
unsizable. The pipeline fails the run if a target breaks this.

An `update` is reducing if no leg grows or flips: on every leg of the update or
with a nonzero filled quantity (a dropped leg has target 0), the target lies between
zero and the filled quantity, both included. Closes and reducing updates are never
scaled or vetoed. The Risk manager decides whether and at most how much. It
sees all proposed orders of the decision at once, grouped by intent, plus the portfolio
view, the intent books and the data view at decision time; ADR 0001 guarantees there are no open orders
then. It processes closes and reducing updates first, then opens and the other updates
in the order the strategies emitted them. It returns one decision per `open` or
non-reducing `update`: a scale factor f in (0, 1], where f = 1 is pass and f < 1 carries
a reason, or a veto with a reason. It never increases the target, flips a direction or
changes legs or weights, and never scales or vetoes a `close` or a reducing `update`;
the end state it allows is always at most the strategy's target. The pipeline enforces
this: a decision on a `close` or a reducing `update`, a missing decision, a scale with a
factor outside (0, 1) or without a reason, and a veto without a reason fail the run; f = 1
is a pass, not a scale. A scale or veto applies to all legs of an intent together.

**Scaling and rounding.** The scale factor applies to the target, not to the change:
the end state per leg is f · target quantity, rounded toward zero to whole shares, and
netting receives per leg the end state minus the intent's filled quantity. f enters the
product exactly in its shortest round-trip decimal form, the form the audit trail stores
(ADR 0006), so every end state can be checked by hand from its row. The proposed
order stays target minus filled; there is no separate term for the quantity after the
Risk manager. Scaling
the change instead would mix old and new leg ratios (filled (2 A, −3 B), target
(4 A, −4 B), f = 0.5 on the change gives (3 A, −3.5 B), matching neither); scaling the
target keeps the intent's leg weights. For an `open` both are the same. An end state
below the filled quantity is allowed: the Risk manager answers the strategy's record
with a smaller end state, which is still at most the target. f = 0 is not allowed,
because it would be a liquidation. A veto is not a scaling: it leaves the intent's
holdings unchanged, so a vetoed mixed `update` (some legs reducing, some increasing)
blocks its reducing legs too. This is accepted, because risk does not rise above the
current state. If a leg with a nonzero target gets an end state that rounds to zero,
the intent is vetoed with a recorded reason. Rounding happens in this one place, and
nothing flows back into Portfolio construction.

**Several strategies.** A run has one strategy for now, but nothing assumes it:
Portfolio construction, the Risk manager, netting and the audit trail key by (strategy
ID, intent ID).

**Netting.** Netting is a fixed, deterministic framework step after the Risk manager, not
pluggable. Positions after trading are the same with or without netting; only orders and
costs differ, so per-intent risk decisions stay valid. Per instrument, the legs of all
approved intents become allocations (strategy ID, intent ID, signed quantity). The
offsetting part of opposite allocations is an internal cross; only the net remainder
becomes an order, carrying its market allocations. An intent's leg on one instrument has
at most one crossed and one market allocation. On the larger side the crossed quantity is
shared pro rata by quantity in whole shares by the largest-remainder method: each
allocation first gets its pro-rata share rounded down, and the remaining shares go one at
a time to the allocations with the largest fractional parts, ties in the processing order
(closes and reducing updates first, then emission order). An instrument whose allocations
cancel out completely sends no order.

Example: X sells 100 A; Y and Z each buy 60 A. X has 100 crossed; Y and Z each have 50
crossed and 10 market; one order buys 20 A.

**Reference price.** One pure function, reference price (instrument, fill slot, fill
convention, data view), returns the price field that the fill convention of ADR 0001
selects at the fill slot. It is the only interpretation of the fill convention: the
native backend uses it for fill prices before slippage, and internal crosses settle at
it.

**Internal crosses.** A cross is resolved by Order management in the step 1 that settles
its decision's net orders (ADR 0001; for (0, close) that is step 1 of the next session),
when the price at the fill slot is known under every fill convention, at the reference
price with no commission and no slippage. The Engine triggers it per decision whose fill
slot is due and supplies the reference price at the slot; it still knows no intents. If
the price is missing, the crossed allocations expire; a decision whose fill slot lies
after the period end expires them in the final step. A cross's outcome depends only on the
reference price; the market part's outcome is whatever the Engine reports for the net
order. Both are independent per allocation, so no backend needs special handling.
Portfolio accounting never books crosses, because they change no position and no cash; it
books only the Engine's fills of net orders.

**Fills of net orders.** A fill goes to the order's market allocations in full; each
commission line is shared pro rata by quantity in cents by the largest-remainder method of
Netting, so the shares add up to each line exactly and none is negative; an allocation's
commission share is the sum of its shares (ADR 0006). An expired order expires all its
market allocations.

**Expiry.** An allocation expires when it is not filled at its fill slot: a market
allocation when its net order expires, a crossed allocation when the reference price is
missing. It is not carried forward (ADR 0001). Stage 1 causes: no price at the fill slot
(e.g. a halt or delisting) or a fill slot after the period end.

**Money.** Monetary amounts (price times quantity, commission, cash, commission shares)
are `Decimal`, not float, so the remainder rules add up exactly.

**Order management.** In every run, whatever its trace selection, Order management, a
module outside the Engine like Portfolio accounting, keeps the blotter (all orders with
their fills and expiries) and the audit trail. The audit trail records explicitly, per
strategy record (`open`, `update` or `close`) and leg: the record itself (lifecycle, legs,
weights, strength), the target (Portfolio construction), the proposed order, the fate
(factor f and reason), the end state, the allocations (crossed or market), the order, and
the fill or expiry. Reconstructing an intent's history never depends on recomputing
targets or end states. The pipeline feeds it records, targets, proposed orders, fates, end
states, allocations, crosses and the decision's marks; the Engine feeds it orders, fills
and expiries by order ID; per fill, the commission lines Portfolio accounting computed,
which Order management splits onto the fill's market allocations; and, per decision whose
fill slot is due, the reference price at that slot, at which Order management settles the
decision's crosses. Portfolio accounting stays the only place that books commission; the
cost estimate of ADR 0005 calls the same commission component on hypothetical fills and
books nothing. The mapping order → allocation → intent lives there. It also derives each
intent's filled quantity per leg and its status from the allocation outcomes; the
pipeline and the intent book query it, so there is no second count. The audit chain is
strategy record → target → proposed order → fate → end state → allocation (crossed or
market) → order → fill or expiry. Run puts the blotter and the audit trail into the run
result.

**Feedback to the strategy.** At its next decision time, through the same channel as
fills and expiries (ADR 0001), the strategy receives per `open`, `update` or `close` of
its previous decision the fate (passed, scaled with factor and reason, vetoed with
reason, or rejected as unsizable) and per allocation its outcome: filled (quantity,
price, commission share, crossed or market) or expired with a reason. This attributes
trading PnL (fills, crosses, commission) per intent. The shape of the feedback and the
intent book is in ADR 0005. Mark-to-market items (borrow, dividends) arise on the net position per
instrument and are not attributed to intents.

**Stops.** Stops per intent (stop-loss, trailing stop, time stop) belong to the
strategy, which emits a `close` or a reducing `update`. Portfolio-level stops belong to the Risk manager later.

**Step order.** The pipeline runs inside step 3 of ADR 0001, right after the daily
decision; its orders are what step 4 queues. A refit produces no intents.

**Stage 1.** Stage 1 ships exactly one implementation of each interface: EqualSize and
PassThrough. EqualSize sizes the target of every `open` and `update` to the same gross
notional N, its only parameter: leg quantity = N · wᵢ / Σ|w| / close of the leg at
decision time, rounded toward zero to whole shares; a leg without that close, or a leg
with a nonzero weight that rounds to zero shares, makes the `open` or `update` unsizable. EqualSize ignores strength. An `update` with unchanged
weights re-sizes to N at the current close and so creates turnover and costs;
strategies should send updates only when they intend a change.
PassThrough passes every intent and records it. Netting, allocations, internal crosses,
the blotter and the audit trail are also Stage 1.

## Consequences

- Each order traces back to the intents behind it, and an intent's history (e.g. a
  spread position) can be rebuilt from the audit trail, while the Engine and backends stay free of intents.
- Sizing and limits are swappable per run and comparable like strategies; a run's
  result says which models produced it.
- Netting saves orders and costs from the start; per-intent risk decisions are
  unaffected.
- The fill convention has one interpretation, shared by the native backend and the
  crosses.
- Required test: a synthetic case with opposite intents on the same instrument in the
  same decision, with hand-checked quantities, prices and costs per intent.
- Required test: an `update` that changes leg ratios and is scaled by the Risk manager,
  with hand-checked targets, proposed orders, end states and the quantities netting
  receives.
- Constraints: the run config names the Portfolio construction and Risk manager
  implementations with their parameters and no defaults (#8). The Strategy interface
  takes intents as the strategy's output contract from here; [ADR 0005](0005-strategy-interface.md)
  (#9) defines the full interface, including the intent lifecycle and the feedback
  channel. The run result contains the blotter, the audit
  trail and the models used with their parameters, with monetary amounts as `Decimal`
  (#10). Portfolio accounting keeps monetary amounts as `Decimal`.
- Rules out: strategies sending orders or quantities, a Risk manager that
  enlarges or reshapes an intent, partial vetoes of an intent's legs, and the Engine
  knowing intents.
- Open points, not decided here: net exposure caps (a gross exposure cap and a per-intent
  cap: ExposureLimits, [#320](https://github.com/alphachain-trading/windtunnel/issues/320));
  per-instrument limits
  with real leg weights; position count caps; group or sector exposure; correlation and
  dependency checks; a drawdown kill switch, which needs a Risk manager that creates
  exits ([#38](https://github.com/alphachain-trading/windtunnel/issues/38)); volatility
  sizing; capital
  allocation across several strategies; allocation of partial fills (pro rata is the
  default candidate, relevant only once volume limits exist,
  [#42](https://github.com/alphachain-trading/windtunnel/issues/42)); attribution of
  mark-to-market items (borrow, dividends) to intents.
