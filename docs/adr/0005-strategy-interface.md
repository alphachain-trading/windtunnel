# 0005. Strategy interface

## Status

Proposed

Date: 2026-11-11

Amended: 2026-11-15 ([#16](https://github.com/alphachain-trading/windtunnel/issues/16)):
a refit may keep the previous fitted state.

Amended: 2026-11-16 ([#53](https://github.com/alphachain-trading/windtunnel/issues/53)):
the strategy does not receive its strategy ID.

Amended: 2026-11-21 ([#59](https://github.com/alphachain-trading/windtunnel/issues/59)): one record type per lifecycle; "reducing"
made precise; a leg with a nonzero weight that rounds to zero shares is unsizable; the
Failures list completed; the scale factor enters at its stored decimal form.

Amended: 2026-11-22 ([#60](https://github.com/alphachain-trading/windtunnel/issues/60)): the legs, weights and strength
in force, the stale rule and the arithmetic of the intent book; Order management, not
the backend adapter, builds the feedback; an expiry "after end of period" never reaches
a feedback.

Amended: 2026-11-22 ([#61](https://github.com/alphachain-trading/windtunnel/issues/61)):
crossed allocations enter the intent book's arithmetic at the cross's reference price,
replayed in decision order.

Amended: 2026-11-23 ([#58](https://github.com/alphachain-trading/windtunnel/issues/58)):
instrument attributes are static as of `fetched_at` and contain look-ahead.

Amended: 2026-11-29 ([#161](https://github.com/alphachain-trading/windtunnel/issues/161)):
`min_history` counts the sessions up to and including the period start; the strategy
declares its required instruments.

Amended: 2026-11-29 ([#162](https://github.com/alphachain-trading/windtunnel/issues/162)):
unwind policies are strategy code; every built-in multi-leg strategy has one.

Amended: 2026-11-29 ([#96](https://github.com/alphachain-trading/windtunnel/issues/96),
[ADR 0001](0001-causality-contract.md)): `refit` also runs at the first session of the
period unless the schedule is `never`.

Amended: 2026-12-01 ([#195](https://github.com/alphachain-trading/windtunnel/issues/195)):
Pairs trading and the StatArb pair strategy share one unwind policy.

Amended: 2026-12-02 ([#220](https://github.com/alphachain-trading/windtunnel/issues/220)):
trace records have trace kinds that a component declares with a schema; the refit
context has a trace sink; `trace_enabled` is dropped; a `close` carries an exit reason.

Amended: 2026-12-03 ([#41](https://github.com/alphachain-trading/windtunnel/issues/41#issuecomment-7372850747)):
kind and field names of trace records match the pattern of strategy IDs.

Amended: 2026-12-13 ([#297](https://github.com/alphachain-trading/windtunnel/issues/297)):
the decision context holds a cost estimate, sized against an empty portfolio.

Amended: 2026-12-15 ([#113](https://github.com/alphachain-trading/windtunnel/issues/113)):
Portfolio construction and the Risk manager also receive the intent books of the
run's strategies, by strategy ID.

## Context

[#9](https://github.com/alphachain-trading/windtunnel/issues/9) asks what a strategy
sees, when it is called and what it returns. windtunnel simulates trading strategies in
general; StatArb is one of several, so every decision here is checked against three
reference strategies (test cases only, not built here):

- **Basic StatArb:** multi-leg, mean reversion, weekly refit of hedge ratios.
- **Basic MA crossover trend-following:** one instrument, trailing stop.
- **Basic cross-sectional momentum:** many instruments, ranking, periodic rebalancing.

Earlier decisions bind it:

- [#4](https://github.com/alphachain-trading/windtunnel/issues/4): strategies depend only
  on the Strategy interface; a diagnostics channel exists and is ignored outside trace
  mode; trace mode only observes; an equivalence test guards it; trace mode is not
  Stage 1 scope.
- [ADR 0001](0001-causality-contract.md): decision time is the end of bar t; the data
  view is cut off there; fills and expiries reach the strategy at its next decision
  time; a refit runs before the daily decision of its session with the same data view.
- [ADR 0002](0002-snapshot.md): missing bars stay missing; the strategy declares the
  price basis it requires.
- [ADR 0003](0003-decision-pipeline.md): the strategy emits intents only; Portfolio
  construction sizes, the Risk manager passes, scales or vetoes, netting builds
  allocations; feedback per intent and per allocation.
- [ADR 0004](0004-run-config-and-provenance.md): components take a parameter model with
  no defaults; `seed` is an ordinary parameter; the strategy ID and the refit schedule
  come from the run config entry; the data view starts at `history_start`.

The legacy statarb_sim trader protocol was used as a quarry only. NautilusTrader's
`Strategy` is a class with `on_*` callbacks and imperative order commands
([NautilusTrader v2 facts](../research/nautilustrader-v2.md), section 9).

This decision amends ADR 0001 (the strategy gets its intent book instead of the
portfolio view) and ADR 0003 (intent lifecycle, scaling of the target, allocation
expiry) in place. Terms are used as defined in [GLOSSARY.md](../../GLOSSARY.md).

## Decision

### Shape of a strategy

A strategy is a stateful object. Run builds a fresh instance per run from its validated
parameter model (ADR 0004); parameters have no defaults. The strategy does not receive
its strategy ID, so its behaviour cannot depend on it. It has exactly two entry points
and no event handlers:

```python
class Strategy(Protocol):
    price_basis: PriceBasis  # declared; Run fails on a mismatch (ADR 0002)
    min_history: int         # sessions, computed from the parameters
    required_instruments: frozenset[Instrument]  # computed from the parameters
    trace_kinds: Mapping[str, TraceSchema]       # computed from the parameters

    def refit(self, ctx: RefitContext) -> None: ...
    def decide(self, ctx: DecisionContext) -> list[Intent]: ...
```

The sketch shows the contract, not final names or types.

- `refit(ctx)` runs on the sessions the refit schedule picks within the period and at
  the first session of the period, at most once per session, before that session's
  `decide` (ADR 0001); never when the schedule is `never`. Its context holds the data
  view, the universe, the session and the trace sink. It has no intent book and no
  feedback (ADR 0001).
  A refit never produces intents. Whether the fitted state changes is the strategy's
  decision: a refit may keep the previous fitted state, e.g. when an adopt condition in
  its parameters is not met.
- `decide(ctx)` runs on every session of the period. Its context holds the data view,
  the universe, the session, the intent book, the feedback since the last decision, the
  trace sink and the cost estimate. It returns a list of intents, each a record of one
  of three types, one per lifecycle (see Intents); an empty list is valid. Given the
  legs of an `open` the strategy might emit and a holding period in calendar days, the
  cost estimate returns the round-trip cost and gross notional that the run's Portfolio
  construction and the run's commission, slippage and borrow give at the decision's
  closes, or the reason the legs are unsizable. It sizes against an empty portfolio,
  with no positions and the run's initial capital as cash, so besides its arguments it
  depends only on the data view and the run config. It returns no quantities and does
  not expose the portfolio view.
- There is no start, end or event hook. There is no forced liquidation at the period end
  (ADR 0004), so no end hook is needed.

The strategy does no I/O, reads no clock and uses no global randomness; a strategy that
needs randomness has `seed` as a parameter (ADR 0004). Whether its state must be
serializable is deferred
([#39](https://github.com/alphachain-trading/windtunnel/issues/39); trigger:
checkpoint/resume of a run, or a backend that persists strategy state).

**Minimum history.** The instance reports `min_history`, a number of calendar sessions,
computed from its parameters: the sessions its data view must hold at the first
decision. Before the first step Run fails if `[history_start, period_start]`, both
included, holds fewer sessions. Gaps inside that range are the strategy's to handle.

**Universe and session.** The universe is the run config's `instruments`, fixed for the
run, and comes through the context with the session. Selecting instruments or pairs
from the universe is the strategy's job; the framework has no universe-selection model.
The instance reports `required_instruments`, the instruments it needs in the universe,
computed from its parameters, e.g. the two legs of a pair; it is empty if it needs none.
Before the first step Run fails, naming those that are not in the universe.

**Failures.** Any exception from a strategy makes the run fail. So does an invalid
intent, which is a strategy bug and not a feedback rejection: an object that is none of
the three record types, an empty intent ID, an unknown instrument, empty legs, two legs
on one instrument, all-zero or non-finite weights, a strength that is not finite or ≤ 0,
an `open` whose (strategy ID, intent ID) was already used, an `update` or `close` of an
intent that is not active, more than one record for one intent in one decision, or a
`close` whose exit reason is not a non-empty string. A trace record that does not match
its trace kind's schema also fails the run (see Trace).

### Data view

The data view is a `Protocol`; numpy is the only library in it. Strategies need no
pandas or polars types; conversions are strategy-side helpers.

- `sessions` and `instruments`: index tuples.
- `bars(field, instruments=None, lookback=None)`: a dense two-dimensional array,
  sessions × instruments, aligned to the calendar. A missing bar or a null field is NaN.
- `dividends()` and `splits()`: the events whose availability time is at or before the
  cutoff.
- `instrument_attributes()`.

A halt, an instrument not yet listed and a delisted instrument all show as NaN, with no
distinction, because the snapshot makes none (ADR 0002); telling them apart is deferred
([#40](https://github.com/alphachain-trading/windtunnel/issues/40); trigger: permanent
instrument IDs).

**Causality by construction.** Each call gets a new immutable view with a fixed cutoff
over shared read-only arrays (zero-copy slices, numpy `writeable=False`); there is no
per-session copy of history and no moving cursor. A view the strategy keeps from
session t never shows later data. There are no runtime checks; the contract test of
ADR 0001 is the guard.

### Intents

An intent is the target state of a bundle of legs. "Combo" is the industry synonym; the
framework has no other top-level type for composite holdings.

- **Legs:** a list of (instrument, signed relative weight). A single instrument is one
  leg. Direction lives only in the signs of the weights.
- **Strength:** required, > 0, no upper bound, interpreted only by Portfolio
  construction. Stage 1's EqualSize ignores it.
- **Lifecycle:** each lifecycle has its own record type, so the lifecycle is the
  record's type, not a field. An `open` (`OpenIntent`) starts an intent and carries the
  intent ID, legs, strength and the optional strategy reference; an `update`
  (`UpdateIntent`) restates its full target and carries the intent ID, legs and
  strength; a `close` (`CloseIntent`) ends it and carries the intent ID and the exit
  reason but no legs, because the framework derives legs and quantities from the intent's
  filled quantities.
  `Intent` is the union of the three.
- **Identity:** the intent ID is a `str` the strategy chooses. The composite key
  (strategy ID, intent ID) identifies the intent for its whole life; there is no
  globally unique intent ID, which would couple strategies or need randomness. A flat
  form `"{strategy_id}/{intent_id}"` may be derived for logs or display but is never
  stored. The framework sets the strategy ID from the run config entry.
- **Strategy reference:** optional, carried only by the `open` record and therefore
  immutable, recorded but not interpreted (e.g. a candidate ID shared by several intents when scaling in).
- **Exit reason:** required on every `close`: a non-empty string saying why the strategy
  closed the intent, e.g. a z-score exit, a time stop or an unwind. Recorded on the
  `close` row of the audit trail and not interpreted. Every `close`, including one sent
  again, states its own.

The target state is per intent, not per instrument. Intents of one strategy may overlap
on instruments; netting handles that (ADR 0003). Scaling in is either a new intent or an
update, the strategy's choice. An update may add and drop legs, up to replacing all of
them: an intent's identity is the strategy's thesis, not its instruments. Keeping a pair
stable is strategy discipline, not a framework rule.

**In the pipeline** (ADR 0003, amended):

- Portfolio construction sizes the target of an `open` or `update`; the proposed order
  per leg is target minus the intent's filled quantity. A `close` passes unsized with
  minus the filled quantity. An `open` or `update` without a price for a leg, or with a
  leg of nonzero weight that rounds to zero shares, is rejected as unsizable; a rejected
  update leaves the holdings unchanged.
- An `update` is reducing if no leg grows or flips: on every leg of the update or
  with a nonzero filled quantity (a dropped leg has target 0), the target lies between
  zero and the filled quantity, both included. Closes and reducing updates are never
  scaled or vetoed.
- For an `open` or non-reducing `update` the Risk manager returns a scale factor
  f ∈ (0, 1] (f = 1 is pass) or a veto. The end state per leg is f · target, rounded
  toward zero to whole shares; netting receives end state minus filled, while the
  proposed order stays target minus filled. f enters the product exactly in its shortest
  round-trip decimal form, the form the audit trail stores (ADR 0006), so every end state
  can be checked by hand from its row. Leg weights are kept. An end state below the filled quantity is allowed. f = 0 is not allowed. A
  veto leaves the holdings unchanged, so a vetoed mixed update blocks its reducing legs
  too. A leg with a nonzero target whose end state rounds to zero vetoes the intent.
- With EqualSize an update with unchanged weights re-sizes to N at the current close and
  so creates turnover and costs; strategies should send updates only when they intend a
  change.

**Status.**

| Status | When | Final |
|---|---|---|
| `active` | an `open` passed the Risk manager (possibly scaled) and at least one leg filled | no |
| `vetoed` | the `open` was vetoed | yes |
| `rejected` | the `open` was rejected as unsizable | yes |
| `expired` | the `open` passed but all its allocations expired, no leg filled | yes |
| `closed` | the intent book shows zero on every leg after a `close` | yes |

An `open` with no leg filled never becomes `active`, so an expired `open` leaves no
zero-quantity intent behind. An `active` intent can still reach zero quantity on every
leg: e.g. filled A|B, then an `update` to X|Y; A and B reduce to 0, X and Y expire. The
intent stays `active` with zero quantity on all legs; there is no auto-close. That is
leg risk, visible in the intent book and the feedback, and the strategy decides: retry
by `update`, or `close`, which then closes it without orders. An auto-close would
override unwind policies
([#19](https://github.com/alphachain-trading/windtunnel/issues/19)). An `open` with some
legs filled and others expired becomes `active`: that is leg risk. There is no atomic
all-or-nothing execution, which would be unrealistic, would flatter multi-leg results
and would conflict with netting. If the allocations of a `close` expire, the intent stays
`active` with what remains and the strategy sends the `close` again; the framework
never retries (ADR 0001). An ID is never reused, whatever the final status.

**Allocation expiry.** An allocation expires when it is not filled at its fill slot: a
market allocation when its net order expires, a crossed allocation when the reference
price is missing. It is not carried forward (ADR 0001). Stage 1 causes: no price at the
fill slot (e.g. a halt or delisting) or a fill slot after the period end.

**Leg risk** is the strategy's responsibility. The framework neither retries nor
force-closes; it makes the state visible (`expired(reason)` in the feedback, filled ≠
target in the intent book). A strategy with multi-leg intents needs an explicit policy,
e.g. retry the missing legs by `update` for up to k sessions, then `close`. Such
policies are strategy code (see Boundary to StatArb building blocks); every built-in
strategy with multi-leg intents has one: Pairs trading and the StatArb pair strategy,
which share it.
The portfolio-level safety net belongs to
[#38](https://github.com/alphachain-trading/windtunnel/issues/38).

### Intent book

The strategy does not receive the portfolio view: it sees no net positions, no cash and
no other strategies (amends ADR 0001). The portfolio view stays an input to Portfolio
construction and the Risk manager, together with the intent books of the run's strategies.
Instead the strategy gets a read-only intent book of its own intents, maintained by the
framework from allocation outcomes. Per intent:

- intent ID, strategy reference, status, session of the `open`;
- the legs with their weights and the strength in force: those of the intent's last
  record that was neither vetoed nor rejected as unsizable (a scaled record's own, not
  its end state); none after a `close`;
- per leg: signed filled quantity, average entry price (average-cost method), realized
  trading PnL and commission;
- Intent PnL = realized + unrealized − commission, summed over the legs, valued at the
  marks of step 2, the same marks as Portfolio accounting's (ADR 0001, Mark price and
  borrow). It is stale if any leg with nonzero filled quantity has a stale mark. Borrow
  and dividends are not attributed to intents (ADR 0003).

Monetary amounts are `Decimal`. Products are exact; the average entry price is rounded to
scale 6, realized PnL is quantized to scale 2 per reducing filled allocation and summed,
and unrealized PnL is quantized to scale 2, all with ROUND_HALF_EVEN. A leg's filled
allocations, crossed or market, are replayed in decision order, a crossed allocation
before the market allocation of the same decision; a crossed allocation counts at the
cross's reference price, a market allocation at its fill price. The average entry price
changes only when a leg grows and restarts from zero quantity. Realized PnL per reducing
filled allocation = (average entry price − price) · reducing quantity change; on a flip
the reducing part realizes and the rest opens at that price. Unrealized PnL = (mark −
average entry price) · filled quantity.

A leg dropped by an update stays in the book with filled
quantity 0 and its realized PnL and commission until the intent is closed, so Intent PnL
stays correct. A leg added again later restarts its average entry price from zero
quantity. The book holds the active intents plus those that reached a final status since
the last decision; in Stage 1 these are exactly the intents that had a record in the
previous decision, because only the strategy's records change an intent
([#38](https://github.com/alphachain-trading/windtunnel/issues/38) must revisit this). Older history is the strategy's own state. ADR 0001 guarantees there
are no open orders at decision time, so the book is settled when `decide` runs.

### Feedback

Feedback is the list of events since the last decision, through the same channel for
fills and expiries (ADR 0001); the book is the state, the feedback the events. Per
`open`, `update` or `close` of the previous decision:

- its fate: `passed`, `scaled(factor, reason)`, `vetoed(reason)` or
  `rejected_unsizable(reason)` (ADR 0003's names);
- its allocation outcomes per leg: `filled(quantity, price, commission share, crossed |
  market)` or `expired(reason)`. An expiry "after end of period" (ADR 0004) is recorded
  in the final step, after the last decision, so it never reaches a feedback; the
  allocations table holds it (ADR 0006).

A further event kind is reserved: an intent reduced or closed without a record from the
strategy, with its source (Risk manager or Engine) and a reason. A strategy must accept
it. Stage 1 never emits it; its name, fields and mechanism belong to
[#38](https://github.com/alphachain-trading/windtunnel/issues/38). That is distinct from
the Risk manager scaling a strategy's record to an end state below the current holdings,
which is decided above.

### Stops

Intent-level stops (stop-loss, trailing stop, time stop) live in the strategy, which
emits a `close` or a reducing `update`. Portfolio-level de-risking (drawdown, kill
switch, exposure limits) lives in the Risk manager (#38). Instrument events (delisting,
corporate actions) belong to the Engine and the data. Stops act only at decision time,
the end of bar t; there are no intrabar stops. This is a model limitation: a stop
triggers on the close and fills per the fill convention, never at the stop level.

### Trace

A component may write trace records: diagnostic values at decision time, in `decide` and
in `refit`, through the trace sink of its context. A trace record names its component (a
strategy by its strategy ID) and its trace kind, and holds the session, an optional intent
ID and a flat mapping of field names to values; the framework adds the component and the
session.

**Trace kinds.** A component declares its trace kinds, each with a schema: its fields in
order, each with a type, `bool`, `int`, `float`, `str` or `session`. A field may be
missing (`None`); a float is finite. A strategy reports its kinds as `trace_kinds`,
computed from its parameters; one without trace records declares none. Kind and field
names match `[a-z][a-z0-9_]*`, like a strategy ID, since a kind names a directory and a
field a column; the field names `session` and `intent_id` are reserved.

**Selection.** The trace selection, a run option
([ADR 0004](/docs/adr/0004-run-config-and-provenance.md), Run options), names the trace
kinds a run stores. Run fails before the first step on a kind no component of the run
declares. The sink checks every record against its kind's schema, selected or not, fails
the run on a mismatch, and keeps only the selected kinds. A component does not see the
selection and writes its records whatever it is, so its decisions cannot depend on it.

Trace records are separate from the audit trail and join it by (strategy ID, intent ID)
and session. They are stored next to the run result, outside its fingerprint
([ADR 0006](/docs/adr/0006-run-result-contract.md), Trace records).

### Boundary to StatArb building blocks

The interface allows what [#19](https://github.com/alphachain-trading/windtunnel/issues/19)
needs: multi-leg intents, fitted state kept across refits, per-leg allocation outcomes
that make a one-sided fill visible, and `update` and `close` for re-hedging and
unwinding. Building blocks (stops, spread calculators, unwind policies) are plain
library code the strategy calls; the framework has no hooks for them. #9 defines none.

### Partial fills

Deferred ([#42](https://github.com/alphachain-trading/windtunnel/issues/42); trigger:
liquidity or volume constraints, or another backend; leg risk under partial fills has
the same trigger). The native backend fills completely in Stage 1. The interface does
not assume full execution: the intent book shows filled quantities against the target.

### Check against the reference strategies

- **StatArb:** one intent per spread position with two or more legs; hedge ratios
  refitted in `refit`; a re-hedge is an `update` changing weights; a one-sided fill shows
  as an expired leg allocation and is handled by its unwind policy; z-score exits and
  time stops emit a `close` with their exit reason.
- **MA crossover:** one intent with one leg; the trailing stop keeps its high-water mark
  in strategy state, starting from the book's average entry price; the stop emits
  `close` at decision time.
- **Cross-sectional momentum:** the reference case is a long/short basket, one intent
  whose `update` at each rebalance changes legs and weights; the Risk manager scales or
  vetoes it as a whole, so dollar neutrality holds. The long-only variant uses one
  intent per name: names entering or leaving the ranking are `open` and `close`, with
  risk decisions per name. The Intent definition carries both.

### Check against an event-driven backend

The NautilusTrader adapter wraps the pipeline (ADR 0003). It maps `on_bar(t)` to
`refit` (on refit sessions and at the first session of the period) and `decide`, and
buffers `on_order_filled` and expiry events until step 1, where they reach Order
management, which builds the next decision's
feedback and the intent book outside the backend (ADR 0001, ADR 0008). Nothing in the interface needs batch access to future bars.

## Consequences

- One small interface serves single-instrument, multi-leg and cross-sectional strategies;
  a strategy never touches orders, quantities, the portfolio view or the snapshot.
- Causality holds by construction and costs no per-session copy.
- Instrument attributes are static as of `fetched_at` and contain look-ahead: a later
  change, e.g. a sector reclassification, is visible at every cutoff.
- Per-intent PnL is available to the strategy without its own bookkeeping; attribution
  of borrow and dividends stays open (ADR 0003).
- Strategies must handle leg risk and framework-initiated reductions themselves; the
  built-in multi-leg strategies share one unwind policy.
- Stops act at the close only; intrabar stops are out of the model.
- Constraints: the run result stores the audit trail per decision, with the exit reason
  on its `close` rows (#10); trace records are stored next to it (ADR 0006); Stage 1
  ships the interface and the intent book (#17); the backend adapter buffers fills and
  expiries until step 1 and Order management builds the feedback from them (#16, #15,
  #60).
- Rules out: event handlers on strategies, strategies reading the portfolio view or net
  positions, atomic multi-leg execution, framework retries of expired allocations,
  intrabar stops, and defaults in strategy parameters.
- Open points, not decided here: exits initiated by the Risk manager or the Engine
  (#38); serializable strategy state (#39); distinguishing halts from delistings (#40);
  allocation of partial fills (#42); when a Proposed ADR becomes Accepted
  ([#37](https://github.com/alphachain-trading/windtunnel/issues/37)).
