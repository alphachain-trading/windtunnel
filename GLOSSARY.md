# Glossary

draft, contains legacy terms derived from statarb_sim, not binding!

## Architecture

Terms of the framework's layers. Composite holdings (spreads, baskets, multi-leg
structures) are strategy-level concepts. Portfolio accounting knows only Instrument,
Position and Fill; the framework sees a composite holding only as an intent with its
legs, never what it means.

**Engine**:
The windtunnel layer that runs a run's decision pipeline over one snapshot, session by
session: it drives the session loop through its backend, evaluates the refit schedule,
takes orders, simulates fills and enforces causality. Its implementations are backends.
It keeps no accounts, computes no costs and knows no intents.
_Avoid_: simulator, backtester; "engine" for an external library

**Backend**:
An implementation of the Engine, connected through an adapter, such as the native
backend or NautilusTrader. No backend types cross the Engine interface.
_Avoid_: engine (for the implementation), framework

**Native backend**:
The backend windtunnel implements itself, with no external engine library.
_Avoid_: lean backend, own engine

**Backend adapter**:
The part of a backend that connects it to the Engine interface: it calls the decision
pipeline at decision time and translates orders, fills and expiries, so that no backend
types cross the interface.
_Avoid_: wrapper, bridge

**Instrument**:
One tradable security, such as a stock.
_Avoid_: asset

**Universe**:
The instruments a run may trade: the run config's `instruments`, fixed for the run. The
strategy receives it with every decision and selects from it; the framework has no
universe-selection model. Industry term: (investment) universe.
_Avoid_: watchlist, instrument list

**Required instruments**:
The instruments a strategy needs in the universe, computed from its parameters, e.g. the
two legs of a pair. Run fails before the first step if one is not in the universe.
_Avoid_: strategy universe, dependencies

**Fill**:
One execution of an order for one instrument, with quantity, price and time. The
atomic event that changes a Position.

**Position**:
The signed quantity of one instrument in portfolio accounting: positive is long,
negative is short. Atomic; it knows nothing about strategies, spreads or candidates.
_Avoid_: meta instrument, meta position

**Portfolio accounting**:
The record of a run's positions per instrument, cash, costs and PnL, booked from
fills and mark-to-market. It is the single source of truth for the strategy's portfolio
view and for the run result.
_Avoid_: account, broker; "ledger" as the name of this module (see Ledger)

**Order management**:
The module that keeps a run's orders and their history: the blotter, the mapping from
orders to allocations and intents, the settlement of internal crosses, the audit trail,
and the intent book and feedback built from allocation outcomes. The industry term is
order management system.
_Avoid_: bookkeeping; "ledger" (see Ledger)

**Cost model**:
The formulas that turn fills and held positions into cost lines: commission per fill
of an order and borrow per mark-to-market, as two separate components. Slippage is not
a cost line; it is part of the fill price.
_Avoid_: fees, execution costs

**Commission**:
The charges on a fill of an order: the broker's fee and the regulatory fees passed
through, each its own cost line. Internal crosses carry none.
_Avoid_: fees, transaction costs

**Commission share**:
An allocation's part of the commission of its order's fill: the sum of its shares of
each commission line (largest-remainder method, ADR 0003); 0.00 for a crossed or an
expired allocation.

**Borrow**:
The charge for holding a net short position in an instrument, accrued over calendar
days and booked in arrears at the mark-to-market.

**Slippage**:
The adverse difference between the reference price and the fill price. The backend
applies it; it is not a cost line.
_Avoid_: market impact (a model of it, not the difference itself)

**Session**:
One trading day of an instrument's exchange calendar, the time unit of the daily bar.
A run uses one trading calendar; its sessions are the run's time steps.
Labelled by the exchange's local trading date; looked up in the snapshot's calendar,
never computed from a timestamp.

**Decision time**:
The moment at which the Engine calls the strategy: the end of bar t, after its close
is known. The strategy sees exactly the data stamped at or before it. A refit and the
daily decision of the same session share one decision time, refit first.
_Avoid_: as-of time, signal time

**Fill convention**:
A required field of the run config: a pair (bar offset, price field) that fixes
where an order from decision time t fills. Supported: (0, close), (1, open),
(1, close). (0, close) is a deliberate relaxation: the information set stays causal,
only the execution price is optimistic.
_Avoid_: execution timing, fill mode

**Fill slot**:
The one session and price field at which an order can fill, as given by the fill
convention. If the price is missing there, the order expires.

**Order**:
An instruction to the Engine to trade one instrument, from one decision: the net of
that decision's market allocations on the instrument, carrying those allocations.
Currently only market orders, valid for exactly one fill slot; it either fills or
expires.

**Mark-to-market**:
The step at which Portfolio accounting values positions at the session's close (the
mark price) and books borrow in arrears on the previous session's end-of-session net
short position. A missing close is marked with the last available close and flagged
stale.
_Avoid_: daily mark, valuation, EOD

**Portfolio view**:
The immutable copy of Portfolio accounting's state that Portfolio construction and the
Risk manager receive at decision time. The strategy does not receive it; it gets its
intent book instead.

**Data view**:
The snapshot data cut off at decision time that the strategy receives. Strategies
never hold the snapshot itself.

**Minimum history**:
The number of sessions a strategy's data view must hold at its first decision, from
history start to the period start, both included; computed from its parameters. Run
fails before the first step if history start leaves fewer. See also Lookback.
_Avoid_: warm-up

**Lookback**:
The window length a computation uses, counted in observations of its series on the
session calendar: `lookback` levels span `lookback` sessions, `lookback` returns span
`lookback` + 1. E.g. a filter, an estimation step of a refit or the lookback argument of
the data view's bars(). Distinct from Minimum history.

**Refit**:
The step at which a strategy may recompute its fitted state (e.g. hedge ratios) from the
data view at decision time, on a session the refit schedule picks and, unless the
schedule is `never`, at the first session of the period. The strategy may keep
its previous fitted state, e.g. when an adopt condition in its parameters is not met.
Later decisions use the fitted state until a refit changes it.

**Refit schedule**:
A required rule of the run config over the snapshot's calendar that picks the sessions
on which the strategy may refit (see Refit); the Engine calls the refit on those
within the run's period and, unless the rule is `never`, also at the first session of
the period. E.g. the last session of each ISO week. Distinct
from the legacy *as-of date* and *fit date*.

**Snapshot**:
A frozen market-data set for a set of instruments over a period on one trading
calendar, from one source, identified by its snapshot ID. Never modified and never
filled; every run reads exactly one. Usually a superset shared by many runs.
_Avoid_: dataset, bundle, catalog

**Snapshot ID**:
The identifier of a snapshot, derived from its full content including creation
metadata. Two builds of the same data get different IDs; reuse means referencing an
existing ID.

**Snapshot schema**:
The layout of a snapshot: its tables, columns and types, the manifest format and the
data-quality report's format and constants. Versioned by one integer, the snapshot schema
version (`snapshot_schema_version` in the manifest); a loader rejects an unknown one.
_Avoid_: schema (unqualified)

**Data-quality report**:
The findings of fixed checks on a snapshot's bars, per instrument (ADR 0002), computed by
the snapshot writer and stored in the snapshot. It reports and never fills, corrects or
rejects.
_Avoid_: data profile, validation report

**Snapshot store**:
The local directory holding snapshots by snapshot ID, shared by all runs on a
machine. Its location is environment configuration, never part of a run config.

**Snapshot request**:
The specification a snapshot is built from: source, instruments, period, exchange,
plus the source's own typed parameters (for the synthetic source: generator, generator
parameters and seed). For a real source, the exchange is its ISO 10383 MIC (e.g.
`XNYS`). Recorded in full in the manifest.

**Source**:
A data vendor a snapshot is imported from, such as yfinance. Each source has its own
importer into the one snapshot format.
_Avoid_: provider, feed

**Importer**:
The code that builds a snapshot from one source: it fetches the source's responses
through the download cache, maps them to the snapshot format and hands them to the
snapshot writer. One per source.

**Download cache**:
Raw source responses kept to avoid repeated downloads. Mutable and refreshable; no
run reads it.

**Availability time** (`available_at`):
The time from which a value may be seen by a strategy. Every snapshot timestamp means
this, never the time the value refers to.
_Avoid_: timestamp (unqualified), as-of time

**Price basis**:
How a snapshot's prices treat corporate actions: `split_adjusted` (current) or `raw`.

**Corporate action**:
An event that changes an instrument's shares or pays out value. Currently splits and
cash dividends, stored in the snapshot as events with their ex-session and
availability time.

## Decision pipeline

Terms of the path from a strategy's decision to orders: Strategy → Intent →
Portfolio construction → Proposed order → Risk manager → netting into allocations and
orders → Engine.

**Decision pipeline**:
The fixed path at decision time from a strategy to orders: Strategy → intents →
Portfolio construction → Risk manager → netting → orders. Run assembles it; the Engine
calls it and receives only orders.
_Avoid_: signal pipeline, order pipeline

**Strategy**:
The pluggable component that turns the data view, its intent book, its feedback and
the cost estimate at decision time into intents. Signals and the meaning of composite
holdings stay inside it.
_Avoid_: trader, alpha model

**Cost estimate**:
The pre-trade estimate a strategy gets at decision time for the legs of an `open` it
might emit: the round-trip cost (commission, slippage and borrow over a given number
of calendar days) and gross notional that the run's Portfolio construction and cost
components give at the decision's closes, sized against an empty portfolio with no
positions and the run's initial capital as cash. It books nothing. Industry term:
pre-trade cost estimate, the output of pre-trade transaction-cost analysis (TCA).
_Avoid_: expected fees, cost forecast

**Signal**:
An event on a feature inside a strategy, such as a z-score crossing a threshold. The
framework never interprets signals.
_Avoid_: insight, alpha

**Intent**:
The target state of a bundle of legs a strategy wants, handed to Portfolio
construction. The strategy emits it as records of three types, one per lifecycle:
`open` (legs with signed relative weights, a strength and an optional strategy reference
that the framework records but does not interpret), `update` (restates the full target:
legs and strength) and `close` (the intent ID and an exit reason). Keyed for its whole
life by (strategy ID, intent ID). Status: active, vetoed, rejected, expired or closed.
Industry synonym: combo.
_Avoid_: signal, insight, action, proposal, order

**Leg**:
One instrument of an intent with its signed relative weight. A single-instrument
intent has one leg.

**Strength**:
A required positive scalar of an intent, with no upper bound, interpreted only by
Portfolio construction. Direction lives in the leg weights, never in the strength.
_Avoid_: conviction, confidence, magnitude

**Lifecycle**:
The kind of a strategy's record about an intent, given by the record's type: `open`
starts the intent, `update` restates its full target, `close` ends it.
_Avoid_: action, operation, record type

**Intent book**:
The read-only view of a strategy's own intents that Order management maintains from
allocation outcomes: per intent its status and the strength and legs with their weights
in force, per leg the filled quantity, average entry price, realized PnL and commission,
and its Intent PnL. It holds the active intents and those that became final since the
last decision. No net positions, cash or other strategies.
_Avoid_: portfolio, position book

**Intent PnL**:
The trading PnL of one intent: over its legs, realized PnL plus unrealized PnL at the
marks of the decision's session, minus commission. Stale if a leg with nonzero filled
quantity has a stale mark. Borrow and dividends are not attributed to intents.
_Avoid_: trade PnL, candidate PnL

**Average entry price**:
Per leg of an intent, the quantity-weighted price of the filled allocations, crossed or
market, that grew the leg since it last had zero quantity (average-cost method), at the
fill price or the cross's reference price; reducing allocations leave it unchanged.
_Avoid_: cost basis, VWAP

**Realized PnL**:
Per leg of an intent, the PnL its reducing filled allocations, crossed or market, locked
in: (average entry price − price) × the reducing quantity change, summed, where the
price is the fill price or the cross's reference price.

**Unrealized PnL**:
Per leg of an intent, (mark price − average entry price) × filled quantity.

**Fate**:
The outcome of one `open`, `update` or `close` record in the decision pipeline: passed,
scaled (factor and reason), vetoed (reason) or rejected as unsizable (reason). Recorded
in the audit trail and reported to the strategy in its feedback.
_Avoid_: disposition, verdict, result

**Feedback**:
The events a strategy receives at its next decision time: the fate of each `open`,
`update` and `close` of its previous decision and the outcome of each of their
allocations, filled or expired.
_Avoid_: execution report, events, callbacks

**Trace record**:
A component's diagnostic record at decision time, in `decide` or in `refit`: its
component, trace kind, session, optional intent ID and values. Stored next to the run
result, not in it, and only for the kinds of the run's trace selection. It never
influences decisions and is separate from the audit trail.
_Avoid_: log, debug output

**Trace kind**:
A kind of trace record that a component declares with a schema of named, typed fields,
e.g. a pair strategy's per-session levels.
_Avoid_: trace type, channel

**Trace selection**:
The run option naming the trace kinds a run stores; empty by default.
_Avoid_: trace mode, trace level

**Portfolio construction**:
The pluggable step that decides how much: it sizes the targets of `open` and `update`
intents into proposed orders and is the only place where quantities are created. It
knows nothing about limits.
_Avoid_: sizing engine, position sizer

**Target**:
The per-leg quantities Portfolio construction sizes from an intent's legs, weights and
strength.

**End state**:
The target after the Risk manager's scale factor f, rounded toward zero per leg.
Netting receives the end state minus the intent's filled quantity.

**Proposed order**:
The signed quantity per leg of one intent after Portfolio construction, before the
Risk manager and netting: the target minus the intent's filled quantity, or for a
`close` minus the filled quantity. It never reaches the Engine.
_Avoid_: target position

**Risk manager**:
The pluggable step that decides whether and at most how much: it checks the proposed
orders of a decision against the whole portfolio and passes, scales down the target or
vetoes each intent as a whole, with a recorded reason. It never increases a target,
flips a direction, changes legs or touches a `close` or a reducing `update`.
_Avoid_: risk engine, risk model

**Gross exposure**:
The sum over instruments of the absolute market value of the portfolio's net position,
|position| × price: the long market value plus the absolute short market value.
One intent's Σ |quantity| × price over its legs is its gross notional, not its gross exposure.

**Netting**:
The fixed step that turns, per approved intent and leg, the end state minus the
intent's filled quantity (for a `close`, minus the filled quantity) into allocations,
internal crosses and at most one order per instrument.
_Avoid_: aggregation

**Reference price**:
The price the fill convention selects for an instrument at a fill slot, before
slippage.
_Avoid_: raw price

**Allocation**:
The share of one intent in the trading of one instrument from one decision: strategy
ID, intent ID and signed quantity, either crossed (an internal cross) or market (part
of an order). An allocation expires when it is not filled at its fill slot: a market
allocation when its net order expires, a crossed allocation when the reference price is
missing. It is not carried forward. Stage 1 causes: no price at the fill slot (e.g. a
halt or delisting) or a fill slot after the period end.
_Avoid_: split, sub-order

**Internal cross**:
The offsetting part of opposite allocations on one instrument from one decision,
settled against each other at the price the fill convention selects, with no
commission or slippage, instead of going to the Engine. It changes no position and no
cash.
_Avoid_: crossing trade, internalisation

**Blotter**:
The run's record of all orders with their fills and expiries.
_Avoid_: trade log, order book

**Audit trail**:
The run's record, per decision, of each `open`, `update` and `close`: its target and
proposed order, its fate (passed, scaled, vetoed or rejected as unsizable with its
reason), its end state, for a `close` its exit reason, and its allocations,
internal crosses, orders, fills and expiries, enough to reconstruct an intent's history
(e.g. a spread position).
_Avoid_: trade history, journal

## Strategies

Terms used inside strategies. Entries of the same name under Legacy terms describe
statarb_sim and are not binding.

**Pair**:
A spread with exactly two legs: the first with weight 1, the second with −β, where β is
the hedge ratio.
_Avoid_: couple

**Pair selection**:
The part of a refit at which a strategy chooses, from its eligible instruments (the
instruments it may form pairs from; every two of them form a candidate pair), the
pairs, possibly none, on which it may open intents, e.g. those passing a cointegration test.
Part of the fitted state: it holds until a later refit adopts a new one, and an intent
keeps the pair of its entry. Industry terms: pairs selection (Krauss 2017), formation
(Gatev, Goetzmann and Rouwenhorst 2006).
_Avoid_: activation, screening

**Spread**:
A weighted sum Σ wᵢ·xᵢ of one value xᵢ per instrument, with weights from the strategy's
fitted state. The strategy defines which value, e.g. the log close or a cumulative
residual return. A long spread holds its instruments with the signs of the weights, a
short spread with the opposite signs. It exists only inside a strategy; the framework
sees an intent with its legs.
_Avoid_: spread instrument, synthetic instrument

**Hedge ratio**:
The ratio β of the notional held in a hedging instrument to the notional of a reference
instrument, so that the hedging leg's weight is −β against a reference weight of 1. Part
of the fitted state, estimated at a refit; the estimator is the strategy's choice.
_Avoid_: beta (unqualified), hedge weight

**Z-score**:
How far a spread's current value lies from its mean, in standard deviations: (value −
mean) / standard deviation. Mean and standard deviation are either part of the fitted
state, estimated at a refit, or recomputed at each decision over a window of the
spread's recent values, e.g. rolling or exponentially weighted. A z-score crossing an
entry or exit threshold is a signal.
_Avoid_: normalized spread, score

**Feature**:
A derived series that a pure, deterministic function computes from a data view and, for
a fit-based feature, a fitted state, e.g. returns, residual returns, a spread or a
z-score. Strategies call feature functions; a feature is never an event and never
decides. A fit-free feature's value at session t uses only data at or before t. A
fit-based feature is keyed by a fit ID; its value at t uses data up to the later of t
and the fit's refit session. Industry terms: feature (machine learning), indicator
(NautilusTrader, LEAN).
_Avoid_: input, factor (see Factor), indicator (for the series), alpha

**Fit**:
One estimation at a refit that the strategy adopts, e.g. a factor model's constants and
loadings, or the hedge ratio, mean and standard deviation of a level fit. Its fit name is
its parameter group (`factor_model`, `hedge`); its fit ID, with its pair for the `hedge`
fit of a pair, identifies it. Its parameters are constant for its whole life, and each is
also a fit-based feature, constant in t under that fit ID.
_Avoid_: model, calibration, fit (for a rejected estimation)

**Fitted state**:
The fits a strategy currently uses, one per fit name and, for the `hedge` fit, one per
pair the strategy may open intents on, e.g. a factor model's constants and loadings and a
hedge ratio, each identified by its fit ID, the `hedge` fit with its pair. A new fit
invalidates the fits fitted on it; they are refit at the same refit or the new fit is not
adopted. An intent keeps the fitted state of its entry.
_Avoid_: model, calibration

**Fit ID**:
The identifier of one adopted fit: its fit name and refit session,
`<fit name>-<refit session>`, e.g. `factor_model-2026-03-31`; unique within a strategy,
since a refit runs at most once per session, except that the `hedge` fit of a pair is
unique only within its pair and is identified by its pair and its fit ID. While a
strategy has one refit schedule, a fit shares its refit session with the fits it was
fitted on. A refit that keeps the previous fit issues none. Every fit-based feature is
keyed by the fit ID of the last fit it depends on.
_Avoid_: fit date, fit number

**Total return**:
The return of an instrument including its cash dividends: from close p to close t,
(close_t + D) / close_p − 1, where D is the cash per share of the dividends with ex-session
after p and up to t. A total-return index chains these returns. Distinct from the price
return, which leaves dividends out.
_Avoid_: adjusted close, dividend-adjusted price

**Factor**:
A common driver of instrument returns, e.g. the return of a market or sector ETF. A
factor model regresses an instrument's return on a constant and factor returns; the
coefficient on a factor is the instrument's loading. Distinct from the Risk manager's
scale factor.
_Avoid_: proxy, benchmark

**Residual return**:
The part of an instrument's return that a factor model does not explain: the return minus
the fitted constant and the loadings times the factor returns. Industry synonyms:
idiosyncratic return, specific return.
_Avoid_: residual (unqualified), residual level

**Exit**:
A strategy's rule for closing an intent, e.g. a z-score crossing its exit threshold or a
time stop; it emits a `close`.
_Avoid_: stop (for every exit)

**Exit reason**:
Why a strategy closed an intent, stated with each `close`, e.g. a z-score exit, a time
stop or an unwind. The framework records it and does not interpret it. Industry usage:
freqtrade's `exit_reason`, which replaced `sell_reason`.
_Avoid_: close reason, sell reason

**Time stop**:
An exit that closes an intent once it has been held a given number of sessions. Industry
synonym: maximum holding period.
_Avoid_: time exit, max holding days

**Cooldown**:
A period after an exit during which a strategy does not enter again, e.g. until its next
valid refit.
_Avoid_: lockout, re-entry delay

**Entry condition**:
A rule a strategy checks before it emits an `open`. Identified by a kind, with required
parameters, it consumes features and records its value each time it is checked. A
strategy opens only if all its entry conditions pass; they combine with AND, without
OR or nesting. One condition may test a signal, e.g. the z-score crossing its entry
threshold; another is no signal, e.g. a minimum ratio of expected gain to cost
estimate.
_Avoid_: entry filter, entry rule (for one condition), entry signal (for an entry
condition)

## Runs

Terms of what a run is made of, how it is identified and what reproduces it.

**Run**:
One execution of one run config. A run is a backtest; windtunnel says run because run
config, run ID and run result build on it. Docs call the layer that performs it the Run
layer (package `windtunnel.run`): it validates the run config, wires the snapshot,
decision pipeline, Engine, Portfolio accounting and Cost model, and hands the run result
to Persistence.
_Avoid_: job

**Experiments**:
The layer on top of the Run layer that produces many run configs (parameter sweeps,
optimisation) and collects their run results. It never calls the Engine.
_Avoid_: study, campaign

**Run config**:
The immutable specification of exactly one run: snapshot ID, instruments, period,
history start, fill convention, backend, initial capital, and every component with all
its parameters and seeds. It contains everything that affects the result and nothing
that does not; with the code and environment recorded in its provenance it determines
the result.
_Avoid_: run definition, settings, config (unqualified)

**Run config ID**:
The identifier of a run config, derived from its canonical form. Equal run configs have
equal IDs, however they were written down.

**Config schema**:
The layout of a run config: its fields and the canonical form its ID is computed from.
Versioned by one integer, the config schema version (`config_schema_version` in the run
config); a loader rejects an unknown one.
_Avoid_: schema (unqualified)

**Provenance**:
The record of the code and environment a run executed with: its code identity with one
hash per local module, its environment, and retrieval metadata (the git commit of each
local module and why the run is not reproducible, if it is not). Kept with the run
result; not part of the run config.
_Avoid_: metadata (unqualified; see Run metadata), environment info

**Code identity**:
The hash of the local code a run loaded at its start: every loaded module that is
neither standard library nor part of a distribution from an accepted install source, by
its raw file bytes. Part of the run ID.
_Avoid_: code version, git SHA (as identity)

**Environment**:
The distributions from accepted install sources with their versions and sources, the
Python build and the platform a run executed with. Part of the provenance and of the
run ID.
_Avoid_: environment info, system info

**Reproducible (run)**:
A run whose code is retrievable: every loaded local file is byte-identical to the
committed blob in its repository's recorded commit, and every distribution comes from
an accepted install source. Recorded as `reproducible` in the manifest; golden runs
require it.
_Avoid_: clean run, strict run

**Run ID**:
The identifier of one run, derived from its run config ID, its code identity and its
environment; git state is not part of it. Running the same run config again with the
same code and environment gives the same run ID and must give the same result.

**Run options**:
Settings of a run that do not affect its result, such as the trace selection, progress
output, parallelism, the run log or `on_existing_run`. Part of neither the run config nor
the run ID; unlike the run config, they may have defaults.
_Avoid_: execution options, settings

**Component**:
A pluggable part of a run, named in the run config with all its parameters: Strategy,
Portfolio construction, Risk manager, commission, borrow and slippage. Each validates
its own parameters; none has defaults.
_Avoid_: plugin, module

**Strategy ID**:
The name the run config gives one strategy: chosen by the user, readable and unique
within the run. It keys intents and the audit trail and stays the same when the
strategy's parameters change. It names the strategy's role in a run, not its
configuration: the identity of a strategy's configuration derives from its component,
normalized parameters and refit schedule, excluding the ID.

**Period**:
The sessions from the period start to the period end, both included, on which a run
makes decisions.
_Avoid_: window, date range, backtest range

**History start**:
The first session the data view may contain, at or before the period start.
_Avoid_: lookback start, warm-up start

**Repeat run**:
A run whose run ID already has a stored run result. The run option `on_existing_run`
decides: `verify` (the default) runs it in full and compares fingerprints, `fail` fails it
before the first step, `skip` returns the stored run result without running. Under
`verify` a different fingerprint fails the run and keeps the new result in the mismatch
directory `runs/.mismatch/<run ID>-<started at>/`, apart from the existing one; neither
result can then be trusted.
_Avoid_: rerun, duplicate run

**Run outcome**:
What a run reports about its run result: `new` (stored for the first time), `reproduced`
(a repeat run with an equal fingerprint; the new result is discarded) or `skipped` (the
stored run result returned without running). Distinct from an allocation's outcome.
_Avoid_: status, result (unqualified)

**Started at**:
The wall-clock time a run began. Run metadata only; part of neither the run config, the
provenance nor the run ID. Distinct from the period start.
_Avoid_: start, run date

## Run results

Terms of what a run stores and what Analysis derives from it. Primary data is what the
run itself produces and what cannot be recomputed; everything recomputable from it and
the snapshot is derived data.

**Persistence**:
The module that stores a run result in a location derived from its run ID and loads it
back.
_Avoid_: storage, store (see Snapshot store)

**Analysis**:
The layer that computes artifacts from stored run results only.
_Avoid_: reporting (artifacts are its output, not its name)

**Run result**:
What a run itself produces and what cannot be recomputed, stored in one directory per
run ID: the deterministic part (identity: run config, run config ID, run ID, snapshot ID,
provenance; and the result tables) and the run metadata. Never overwritten and never
partial: a failed run leaves none. Everything recomputable from a run result and its
snapshot is derived data (artifacts and reports), not part of it.
_Avoid_: output, results (plural, unqualified), report

**Run metadata**:
The documentary part of a run result: started at, duration, hostname and OS kernel
release. Part of no ID and not of the fingerprint.
_Avoid_: metadata (unqualified)

**Run log**:
The per-run log file of one run under `<data root>/logs/`: progress and overview only
(start, one session summary per session, end or failure). Not part of the run result,
not deterministic, never read by a run.
_Avoid_: trace (see Trace record), audit trail

**Result tables**:
The tables of a run result's deterministic part: the ledger, cost lines, dividend lines,
the blotter (orders and fills) and the audit trail (audit records, audit legs,
allocations). The fingerprint covers exactly these.

**Ledger**:
The part of a run result holding the per-session series of end-of-session cash,
positions and marks. A record in the run result, not the name of Portfolio accounting.
The open positions at the final mark are the positions of its last session.

**Cost line**:
One booking of a fee or of borrow: commission lines (brokerage, SEC fee, FINRA TAF, CAT
fee) per fill, borrow per instrument and mark-to-market.

**Dividend line**:
One booking of a cash dividend on a position at its ex-session, negative for a short
position. Not a cost line.

**Result schema**:
The layout of a run result: its tables, their columns, types, decimal scales and keys,
the manifest format and the fingerprint's canonical encoding. Versioned by one integer,
the result schema version (`result_schema_version` in the manifest).
_Avoid_: schema (unqualified)

**Fingerprint**:
SHA-256 over the canonical encoding of a run result's result tables and its result
schema version. Equal fingerprints mean equal results, independent of the run's
identity. Used for repeat-run checks and golden runs.
_Avoid_: checksum, result hash

**Artifact**:
Derived data stored as one table: anything recomputable from a run result and its
snapshot, such as per-intent PnL, performance metrics and the equity curve. Produced by
Analysis, stored apart from the run result under `artifacts/<kind>/v<n>/`, versioned per
kind by an integer and never part of the fingerprint. Stale when its version is not the
kind's current one or when it was derived from a different fingerprint. Not the primary
output of a run, as in some experiment trackers. Reports are derived data but not
artifacts.
_Avoid_: output, result

**Performance metrics**:
The risk and return statistics of one run (e.g. total net PnL, maximum drawdown, Sharpe
ratio), computed by Analysis from the stored run result as an artifact. The list is not
fixed.
_Avoid_: KPIs, statistics

**Equity curve**:
The per-session series of a run's equity, cash plus the market value of its positions at
the session's marks, with the daily return against the previous session's equity. An
artifact computed by Analysis from the ledger.
_Avoid_: NAV, portfolio value, balance

**Report**:
A derived view of one stored run result for people to read, e.g. an HTML file with plots
and a metrics table. Recomputable and not an artifact: never part of the fingerprint, and
its bytes are not compared between runs. Not the data-quality report of a snapshot.
_Avoid_: tear sheet, tearsheet, artifact

## Validation

Terms of how windtunnel is tested without an oracle.

**Golden run**:
A committed reference run result of a fixed run config on a committed snapshot,
generated from a reproducible run, against which a test compares a fresh run of that config:
by fingerprint on a platform matching the reference provenance, otherwise table-wise
within tolerance. The industry term for the technique is golden master testing.
_Avoid_: golden master, snapshot test, baseline

**Probe strategy**:
A test-only strategy whose intents depend on every value in its data view, so any data
after decision time that reaches the view changes a decision. Used by the causality
contract test.
_Avoid_: canary, spy, leak detector

**Scripted strategy**:
A test-only strategy that emits intents from a schedule in its parameters and ignores
its data view. It may check expected feedback, intent book state and refit sessions,
failing the run on a mismatch.
_Avoid_: dummy strategy, mock strategy

**Scripted risk manager**:
A test-only Risk manager that returns, from a schedule in its parameters, a scale factor
or a veto per intent and decision, so tests can drive the Risk manager's paths.
_Avoid_: mock risk manager, dummy risk manager

## Legacy terms from statarb_sim

> Imported from legacy; definitions describe legacy behaviour until revised.

Core domain terms of the pipeline (candidates → residuals → simulator), defined as the
code implements them. Process terms (epic, milestone, …) live in
[CONTRIBUTING.md](CONTRIBUTING.md). Changes to an existing definition need explicit
approval.

**As-of date** (`asof_date`) — The outer refit date at which a candidate's weights were
fitted. The weights stay frozen at this date for the candidate's lifetime, and the
simulator rebuilds the candidate's residuals with the residual model fitted at this
date, never at the simulation day. Outer refit dates come from a frequency walk or an
explicit date list. Distinct from *fit date*. Defined in: `src/simulator/types.py`
`CandidateRef`; `src/candidates/pair_candidate_panel_creator.py`
`resolve_asof_datetimes`.

**Candidate** — Superseded in windtunnel by *candidate pair* (see **Pair selection**);
the legacy meaning below is not a windtunnel term. One pair scored at one as-of date
with one hedge ratio method: frozen
weights plus mean-reversion diagnostics, identified by `candidate_id` (a 16-hex hash
of group, candidate type, hedge ratio method, as-of datetime and spread id). The
candidate panel holds every scored candidate including invalid ones (`is_valid`,
`why_invalid`); `select_candidates` filters it to the selected panel, which the
simulator turns into `CandidateRef`s. Defined in:
`src/candidates/pair_candidate_panel_creator.py` `_build_pair_candidate_rows_for_date`;
`src/candidates/candidate_panel.py` `make_candidate_id`; `src/simulator/types.py`
`CandidateRef`.

**Entry / exit** — An entry is an `OpenCandidateAction` the trader emits for an active,
signal-ready candidate with no open position on the same `(spread_id, residual_key)`:
long (direction +1) if z-score ≤ −`entry_z`, short (−1) if z-score ≥ `entry_z`. An
exit is a `CloseCandidateAction` with reason `exit_rule`, `time_stop_<n>d`
(`days_open` ≥ `max_holding_days`) or `z_cross` (long: z ≥ −`exit_z`; short:
z ≤ `exit_z`). Defined in: `src/simulator/traders/pair_spread_mean_reversion.py`
`_threshold_entries`, `_generate_closes`.

**Fit date** (`fit_date`) — The date a residual model was fitted, using only data up to
and including that date; the key of `residual_params.parquet`. The offline panel path
fits on every business day; the in-simulator candidate generator fits on outer refit
dates only. Defined in: `src/residuals/causal_residuals.py` `fit_causal_residual_model`,
`save_residual_params`.

**Group** (`group_id`) — A set of member tickers within which pairs are formed,
together with a proxy ETF, a benchmark and a risk-free series; residual models are
fitted per group. A ticker belongs to exactly one group. The market data layer calls
these sectors. Defined in: `src/data/returns.py` `GroupReturnBundle`;
`src/types/common.py` `GroupId`.

**Hedge ratio** — The weight β of a pair's right leg relative to its left leg, giving
weights `[1, −β]`. Chosen by `hedge_ratio_method`: `unit` (β = 1), `ols` (OLS without
intercept of left on right residual returns) or `pca` (second principal component of
the 2×2 covariance, scaled to left = 1, right negative). Estimated on the trailing
`hedge_ratio_lb` window of the pair's own non-NaN rows, and only if at least `min_obs`
rows remain. Defined in: `src/candidates/pair_candidate_panel_creator.py`
`_compute_pair_weights`; `src/residuals/spreads.py` `ols_beta_no_intercept`.

**Mean-reversion diagnostics** (`kappa`, `half_life`, `mr_score`) — From the regression
Δx_t = a + b·x_{t−1} on the demeaned spread level x: `kappa` = −b,
`half_life` = ln 2 / `kappa`, `mr_score` = `kappa` / std of the regression residuals.
Computed at panel build over `mr_diag_lb` with validity gates (`min_kappa`,
`max_half_life`, …), and in the simulator over `MRDiagnosticsConfig.lookback`. Defined
in: `src/candidates/pair_candidate_panel_creator.py` `_fast_pair_diagnostics`;
`src/simulator/candidate_signals.py` `_compute_mr_diagnostics`.

**Pair** — A spread with exactly two legs (`candidate_type == "pair"`, `n_legs == 2`).
Its spread id is `A|B` with tickers sorted alphabetically; the first ticker is the
left leg (weight 1). The only candidate type the pipeline produces. Defined in:
`src/candidates/pair_candidate_panel_creator.py` `PairSpreadConfig`;
`src/residuals/spreads.py` `generate_spread_ids`.

**Residual** (residual return) — A member ticker's return minus a weighted
least-squares fit on a constant, the benchmark return and the proxy's own residual
(the proxy regressed on constant + benchmark). Optionally on excess returns
(risk-free subtracted) and with leading residual principal components projected out.
Configured by `CausalResidualConfig` (modes `eq_rolling`, `eq_expanding`,
`decay_expanding`) and identified by its `residual_key`, e.g. `exp_hl504_mh1008_rf`.
Fitted causally at a fit date, then applied unchanged to any return slice. Defined
in: `src/residuals/causal_residuals.py` `fit_causal_residual_model`,
`apply_causal_residual_model`, `CausalResidualConfig.key`.

**Spread** — A weighted sum of member tickers' residual returns, Σ wᵢ rᵢ (spread
return); its level is the cumulative sum of spread returns. Identified by `spread_id`,
the member tickers sorted and joined by `|`; the spread id names the members, not the
weights. Defined in: `src/residuals/spreads.py` `spread_id`;
`src/analytics/spread_primitives.py` `compute_spread_level`.

**Spread position** — An open holding in one candidate (`LiveCandidatePosition`), keyed by
`candidate_id`. It carries a direction (+1 long spread, −1 short spread), a
`pair_notional` (gross dollar notional set at entry by `SizingEngine`) and integer
units per ticker: direction × `pair_notional` × wᵢ / Σ|w| / priceᵢ, with the
candidate's weights frozen at entry. Defined in: `src/simulator/types.py`
`LiveCandidatePosition`; `src/simulator/position_translator.py` `translate_open`;
`src/simulator/sizing_engine.py` `SizingEngine`.

**Trade** — One spread position from entry to exit, identified by `trade_id` =
`<entry date>:<first 8 characters of candidate_id>` and recorded at exit as
`ClosedCandidateTrade` with gross and net realised PnL, transaction and borrow costs.
Defined in: `src/simulator/types.py` `ClosedCandidateTrade`;
`src/simulator/simulator.py` `_make_trade_id`.

**Z-score** — (level − mean) / std of the spread level, with mean and std rolling over
`lookback` days or EWM with halflife `lookback` (`ZScoreConfig.method`). With several
lookbacks the z-score is the weighted sum of the per-lookback z-scores (weights
normalised to 1), and `roll_mean` / `roll_std` report the first lookback. A
`timescale_label` (`<residual_key>__zlb<n>` or `__zhl<n>`) names one residual-key and
z-score-config combination. Defined in: `src/simulator/candidate_signals.py`
`_finalize_batch_states`, `_compute_z_score`; `src/simulator/config.py` `ZScoreConfig`.
