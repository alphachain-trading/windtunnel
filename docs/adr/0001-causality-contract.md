# 0001. Causality contract

## Status

Proposed

Date: 2026-11-09

Amended: 2026-11-11 ([#9](https://github.com/alphachain-trading/windtunnel/issues/9),
[ADR 0005](0005-strategy-interface.md)): the strategy receives its intent book and
feedback instead of the portfolio view.

Amended: 2026-11-14 ([#11](https://github.com/alphachain-trading/windtunnel/issues/11),
[ADR 0007](0007-validation-approach.md)): the contract test's assertion distinguishes
fill slots at or before close t from later ones, so it holds under offset-1 fill
conventions.

Amended: 2026-11-15 ([#16](https://github.com/alphachain-trading/windtunnel/issues/16),
[ADR 0009](0009-backend-choice.md)): one session loop instead of "two time loops"; the
NautilusTrader checks are starting material for a re-evaluation, not the first, hard
check of a spike.

Amended: 2026-11-20 ([#56](https://github.com/alphachain-trading/windtunnel/issues/56)):
the refit schedule is evaluated over the snapshot's whole calendar, not over the calendar
limited by the run's period; the period only selects the refit sessions on which the
Engine calls the refit (`period_start` to `period_end`, inclusive).

Amended: 2026-11-20 ([#57](https://github.com/alphachain-trading/windtunnel/issues/57)):
borrow accrues up to close `period_end` and the interval after it is not charged; the net
short position at the end of session t excludes the fills of session t+1 and is valued at
the mark price of t, the stale mark if close t is missing.

Amended: 2026-11-21 ([#100](https://github.com/alphachain-trading/windtunnel/issues/100),
[ADR 0004](0004-run-config-and-provenance.md)): Run rejects an unsupported fill convention
before the run ID, not before the first step.

Amended: 2026-11-29 ([#96](https://github.com/alphachain-trading/windtunnel/issues/96)):
unless the refit schedule is `never`, the Engine also calls the refit at the first session
of the period; if that session is a refit session, the refit runs once.

Amended: 2026-12-01 ([#195](https://github.com/alphachain-trading/windtunnel/issues/195)):
the built-in multi-leg strategies share one unwind policy for one-sided spread fills.

Amended: 2026-12-13 ([#297](https://github.com/alphachain-trading/windtunnel/issues/297)):
the strategy also receives the cost estimate of ADR 0005, which besides its arguments
depends only on the data view and the run config.

Amended: 2026-12-15 ([#113](https://github.com/alphachain-trading/windtunnel/issues/113)):
Portfolio construction and the Risk manager receive the intent books of the run's
strategies, by strategy ID.

Amended: 2026-12-21 ([#408](https://github.com/alphachain-trading/windtunnel/issues/408)):
commission charged on a fill uses point-in-time units; the cost estimate stays in
split-adjusted units.

## Context

windtunnel must compare strategies without look-ahead bias, and results must not depend
on which backend runs the Engine. The legacy statarb_sim decides and fills on the same
close with no explicit model of it
([#14](https://github.com/alphachain-trading/windtunnel/issues/14), finding 7).

[#4](https://github.com/alphachain-trading/windtunnel/issues/4) put Portfolio accounting
and the Cost model outside the Engine. It made the Engine own the call order: fills to
accounting, then the mark-to-market (with borrow), then the strategy with an immutable
portfolio view. The exact order and the mark price were left to
[#5](https://github.com/alphachain-trading/windtunnel/issues/5), with a check that an
event-driven backend could meet the result
([NautilusTrader v2 facts](../research/nautilustrader-v2.md)).

The contract touches the Engine and every backend, Portfolio accounting, the Strategy
interface ([#9](https://github.com/alphachain-trading/windtunnel/issues/9)), the run
config ([#8](https://github.com/alphachain-trading/windtunnel/issues/8)) and the
snapshot ([#6](https://github.com/alphachain-trading/windtunnel/issues/6)).

Terms are used as defined in [GLOSSARY.md](../../GLOSSARY.md).

## Decision

**Decision time.** We will call the strategy at the decision time of each session: the
end of bar t, after its close is known. The strategy sees exactly the data stamped at or
before decision time, i.e. all of bar t and earlier bars, nothing of t+1. The contract
is stated in timestamps, not dates. A snapshot timestamp means "available at" (#6).

**Enforcement.** We will enforce the contract by construction: the Engine hands the
decision pipeline a data view cut off at decision time and an immutable portfolio view.
The strategy receives the data view and a read-only view of its own intents, its intent
book ([ADR 0005](0005-strategy-interface.md)), not the portfolio view. The strategy never
holds the snapshot. A contract test, run through Run and identical for
every backend, changes all data after t and asserts that these stay unchanged: every
result-table row keyed by a session at or before t, every order from a decision at or
before t (instrument, quantity, fill slot), and every fill whose fill slot is at or
before close t. Fills, prices and outcomes at fill slots after close t may differ; under
(1, open) and (1, close) this includes the fill of decision t, whose price lies in the
changed data. Mechanism and scope of the test are in
[ADR 0007](0007-validation-approach.md). There are no runtime access checks.

**Fill convention.** The run config carries a fill convention as a required field
with no default: a pair (bar offset, price field). Supported now: (0, close), (1, open),
(1, close). (0, open) is invalid, because it lies before the decision. Further options
(e.g. VWAP) are added only when needed.

(0, close) is a deliberate relaxation: the information set stays causal, only the
execution price is optimistic, since a real order cannot trade at the close it has just
observed. It is the legacy convention, and it is NautilusTrader's default fill behaviour
for bar data without a latency model.

**Orders.** An order is valid for exactly one fill slot. If the price field is missing
there (halt, gap, delisting), the order expires unfilled and is not carried forward. The
strategy learns about fills and expiries through the same channel, its feedback, at its
next decision time (ADR 0005). There are no atomic combo orders; a one-sided spread fill is the strategy's to
handle ([#19](https://github.com/alphachain-trading/windtunnel/issues/19)).

**Step order.** For each session t the Engine:

1. books to Portfolio accounting the fills whose fill slot lies in session t, each with
   its session and price field;
2. runs the mark-to-market at close t, in which accounting books borrow and the dividends
   whose ex-session is t;
3. on a refit session, and at `period_start` unless the refit schedule is `never`,
   calls the refit once, then runs the decision pipeline for the daily decision:
   the strategy with the data view, its intent book, its feedback and the cost estimate;
   Portfolio construction and the Risk manager with the data view, the portfolio view
   and the intent books of the run's strategies ([ADR 0003](0003-decision-pipeline.md), ADR 0005);
4. queues the returned orders.

A (0, close) fill happens at close t but is booked in step 1 of the next session, with
fill time close t. Cash, positions and PnL are identical to booking it immediately,
because close t is also the next mark's starting price. One loop shape thus serves every
convention, and the strategy sees the fills of decision t at t+1 under all of them.
After the last session, a final step books the remaining fills and runs a final
mark-to-market.

**Mark price and borrow.** The mark price is the close of the session, independent of
the fill convention. A missing close is marked with the last available close and flagged
stale in the run result. Borrow is charged on the net short position at the end of
session t (after all fills of t, including a (0, close) fill, and before any fill of
session t+1), valued at the mark price of t, for the calendar days until the next
session, and booked in arrears at that session's mark-to-market. Borrow accrues up to
close `period_end`: the mark-to-market of `period_end` books the last borrow, and the
interval after close `period_end` lies outside the period and is not charged, so a short
opened by a (0, close) fill at `period_end` pays no borrow. Day-count base and rate
belong to the Cost model.

**Dividends.** With the snapshot's `split_adjusted` price basis
([ADR 0002](0002-snapshot.md)), accounting books a cash dividend at the mark-to-market of
its ex-session: cash per share times the position at the end of the previous session,
credited to longs and debited to shorts. Split events are not booked, because
quantities are already in the split-adjusted basis.

**Point-in-time units.** Per-share fees are charged on actual shares, not adjusted ones.
For a fill of instrument i in session s, the cumulative split factor F is the product of
the ratios of i's splits with ex-session after s; a ratio is new shares per old share
([ADR 0002](0002-snapshot.md)): a 4-for-1 split has ratio 4, a 1-for-8 reverse split
ratio 0.125. Each ratio enters in its stored decimal form (`Fraction(repr(ratio))`), and
F is exact; F = 1 after i's last split. Portfolio accounting passes the commission the
point-in-time quantity q ÷ F and fill price p × F; the quantity may be fractional. The
trade value is unchanged, so only the per-share terms and the minimum per order change.
The cost estimate calls the commission in split-adjusted units, without F. Quantities,
sizing, positions and marks stay split-adjusted (point-in-time books:
[#409](https://github.com/alphachain-trading/windtunnel/issues/409)).

**Refit schedule.** There is one session loop. The refit schedule is a required rule of the run config over the
snapshot's calendar (e.g. last session of each ISO week), so holiday weeks need no special
case; the run's period selects the refit sessions on which the refit is called
(`period_start` to `period_end`, inclusive). Unless the refit schedule is `never`, the
Engine also calls the refit at `period_start`, so a strategy with fitted state has it from
its first decision; if `period_start` is a refit session, the refit runs once.
A refit runs at the decision time of its session, with the same data view as that
session's daily decision and before it, and without a portfolio view, intent book or
feedback. There is no
decision time between bars.

**Backends.** Each backend declares which fill conventions it supports. Run fails before
the run ID if the run config's convention is unsupported
([ADR 0004](0004-run-config-and-provenance.md)).

**Check against an event-driven backend (NautilusTrader v2, from documentation).** The
contract does not assume batch access to future bars:

- (0, close): native, an order from `on_bar(t)` settles against close t without a
  latency model. The adapter buffers the fill and books it in the next step.
- (1, close): native with a latency model.
- (1, open): only through the unproven synthetic-quote workaround; proving it is
  starting material for a re-evaluation of backends
  ([ADR 0009](0009-backend-choice.md),
  [#15](https://github.com/alphachain-trading/windtunnel/issues/15)).
- Steps 1 to 4 map onto buffered `on_order_filled` events and `on_bar`; accounting stays
  outside the backend.

## Consequences

- Every result-affecting timing choice is explicit in the run config: fill
  convention and refit schedule (#8). The trading calendar is the snapshot's calendar,
  fully determined by the snapshot ID and limited by the run's period
  ([ADR 0002](0002-snapshot.md)); this supersedes the earlier constraint that it is a
  separate field of the run config.
- Results are comparable across backends: one loop shape, one mark price and one borrow
  rule, all outside the backend.
- (0, close) results are optimistic on price and must be read as such; comparing them
  with (1, open) or (1, close) shows how much of a result depends on that relaxation.
- The snapshot gives timestamps availability semantics, keeps missing prices missing
  and uses split-adjusted prices plus corporate-action events (#6,
  [ADR 0002](0002-snapshot.md)). Short-leg dividends are therefore booked explicitly.
- Split-adjusted price levels contain look-ahead: a level at t already reflects splits
  after t. Ratios and returns are unaffected. Strategies must not rely on absolute
  price levels (e.g. a minimum-price filter) until a snapshot with the `raw` price
  basis exists.
- Before an instrument's last split, the cost estimate differs from the commission
  charged: it applies per-share fees and the minimum per order to adjusted share counts.
  Whole-share sizing still rounds to whole adjusted shares, which are not whole actual
  shares.
- F treats every event in the snapshot's `splits` as a share split. A source that records
  a distribution or spin-off as a split (ratios such as 1.231) gives a wrong actual share
  count for that instrument, a known limit of the importer (D1 on
  [#383](https://github.com/alphachain-trading/windtunnel/issues/383)).
- F uses splits after s, so a component that sees charged commission (a strategy through
  its feedback and intent book; Portfolio construction and the Risk manager through cash)
  could infer F from it and the adjusted price. This is a known limit: no built-in
  component uses commission as a signal; a user-written one could infer F where a
  per-share term binds.
- The Strategy interface reports expired allocations through the same channel as fills,
  its feedback ([ADR 0005](0005-strategy-interface.md)). The built-in multi-leg
  strategies share one unwind policy for one-sided spread fills.
- Until (1, open) is proven (ADR 0009), a NautilusTrader backend supports only
  (0, close) and (1, close).
- Rules out: same-bar decisions on prices not yet known, orders that live across several
  fill slots, combo orders in the Engine, and implicit defaults for any of the above.
