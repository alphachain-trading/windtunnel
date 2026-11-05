# NautilusTrader v2 facts

Research for [#12](https://github.com/alphachain-trading/windtunnel/issues/12), part of
the map [#3](https://github.com/alphachain-trading/windtunnel/issues/3). Question: is
NautilusTrader v2 worth a spike as the engine of windtunnel?

- **Researched:** 2026-11-05.
- **Version covered:** `2.0.0rc8` (tag `v2.0.0rc8`) unless a finding says otherwise.
  All repo links are pinned to that tag.
- **Method:** reading only. Sources are the repo at the tag (docs, Rust source, generated
  `.pyi` stubs), release notes, the PyPI JSON API and the upstream roadmap issue. Nothing
  was installed or executed.
- **Labels:** findings without a label are stated by a primary source. **Inference**
  means the conclusion is drawn from sources but no source states it. **Unverified**
  means it could not be confirmed. Everything marked this way is collected in
  [Open for the spike](#open-for-the-spike).

`REPO` in the source lists stands for
`https://github.com/nautechsystems/nautilus_trader/blob/v2.0.0rc8`.

## Summary

| # | Point | Answer | Fit |
| - | ----- | ------ | --- |
| 1 | Release status | Release candidate. rc8 is the latest; no final `2.0.0` and no date. | Risk: API still breaks |
| 2 | Python | `>=3.13,<3.15`. 3.14 has wheels. 3.12 was dropped in rc7. | 3.14 fine; our 3.12 floor is not |
| 3 | Two time loops | No such concept, but achievable with one event clock. | Fits |
| 4 | Parquet snapshot | Own catalog and Arrow schema; no snapshot or immutability feature. | Fits with our own freezing |
| 5 | Daily flat borrow charge | Not built in. A custom Python `SimulationModule` can post it. | Workaround, balance only |
| 6 | Close t, fill at open t+1 | Docs: no native next-bar-open fill mode. | Workaround, must be proven |
| 7 | Intraday and live | Yes, same strategy code. RCs are not recommended for real capital. | Fits |
| 8 | License | `LGPL-3.0-only`. | No obstacle found; no legal review |
| 9 | Strategy class | PyO3 base class with `on_*` callbacks and imperative order commands. | Wrappable |

**Assessment: worth a spike.** No point rules it out. The risk sits in points 5 and 6,
which are workarounds derived from documentation and have not been run, and in point 1,
because the API keeps breaking between RCs. The spike should prove those first (see
[Open for the spike](#open-for-the-spike)).

## 1. Release status and what v2 means

**What v2 is.** A replacement of the Cython core by a Rust core with PyO3 bindings. Python
remains the control surface: configuration, composition and user components, while Rust
owns engines, cache, portfolio, message bus, adapters and persistence. The legacy Cython
package was removed in rc3.

**Status.**

- Latest v2: `2.0.0rc8`. Release notes say 28 October 2026 (UTC); the PyPI files were
  uploaded 2026-10-29 02:09 UTC and the GitHub release was published 2026-10-29 04:55 UTC.
  The package classifier is still `Development Status :: 4 - Beta`.
- GitHub releases rc3 to rc8 appeared between 2026-08-21 and 2026-10-29, about every two
  weeks. `develop` already carries `2.0.0rc9` (checked 2026-11-05).
- Default install: plain `pip install nautilus_trader` still gives v1, `1.231.0`
  (2026-08-02). `--pre` is required for v2, and the two APIs differ. Both import as
  `nautilus_trader`, so they need separate environments.
- `1.231.0` is the final release with the Cython v1 core. v1 moves to `develop_v1` and
  gets only critical security backports for about three months.
- No date for `2.0.0`: the upstream RFC calls the cutover gate-based, not calendar-based.

**Stability.** The RFC says to expect breaking changes throughout the RC phase, and the
README describes the RC line as the transition toward a stable 2.x API, with a formal
deprecation process only after that. rc8 alone lists 76 breaking changes, including
replacing `BacktestDataConfig`'s flat catalog fields, and changing the argument order of
`BacktestEngine.add_venue()` models. Many others concern specific adapters or Rust only.
The same release fixes Parquet catalog bugs that lost rows or returned wrong values.

**Conflict in the sources.** The RFC and `MIGRATION_V2.md` count the three months from
"cutover"; the maintainer's update of 2026-08-02 counts them from the stable v2 release.

**Unverified:** whether `2.0.0rc1` was published. rc2 is confirmed by the 1.231.0 notes;
the GitHub release list starts at rc3.

Sources (rc8, read 2026-11-05):

- `REPO/README.md`, `REPO/MIGRATION_V2.md`, `REPO/docs/concepts/python.md`
- `REPO/RELEASES.md` (rc8, rc3 and 1.231.0 sections)
- https://github.com/nautechsystems/nautilus_trader/releases
- https://github.com/nautechsystems/nautilus_trader/issues/4042 (RFC and 2026-08-02 update)
- https://pypi.org/pypi/nautilus_trader/json and https://pypi.org/pypi/nautilus_trader/2.0.0rc8/json

## 2. Python versions

| Version | `requires-python` | Notes |
| ------- | ----------------- | ----- |
| `2.0.0rc8` | `>=3.13,<3.15` | Classifiers 3.13 and 3.14 |
| `develop` (rc9, 2026-11-05) | `>=3.13,<3.16` | Unreleased |
| `1.231.0` (v1) | `>=3.12,<3.15` | Classifiers 3.12 to 3.14 |

- **3.14 is supported.** rc8 ships `cp314` wheels for `manylinux_2_34` x86_64 and aarch64,
  macOS arm64 and Windows amd64, and the same set for `cp313`. No free-threaded wheels are
  listed. `MIGRATION_V2.md` uses 3.14 in its install example.
- **3.12 is gone.** rc7 removed it (#4676).
- No Rust toolchain is needed at runtime with prebuilt wheels.
- rc8 declares `dependencies = []`. pandas appears only in the `visualization` extra.

**Consequence for windtunnel:** our venv (3.14) fits, but `pyproject.toml` declares
`requires-python = ">=3.12"`, `target-version = "py312"` and mypy `python_version = "3.12"`.
Adopting v2 means raising that floor to 3.13.

**Unverified:** that the wheel imports on our machine. Nothing was installed.

Sources (rc8, unless noted):

- `REPO/python/pyproject.toml`; `develop` version of the same file (2026-11-05)
- `REPO/RELEASES.md` (rc7 note)
- https://pypi.org/pypi/nautilus_trader/2.0.0rc8/json (file list)
- `REPO/docs/concepts/python.md`

## 3. Two time loops: weekly refit, daily trading

There is no built-in notion of nested loops. A backtest is one event stream on one clock.
Three mechanisms cover this case:

- **Count in `on_bar`.** Daily bars exist (`BarAggregation.Day`, a time aggregation). The
  callback can test for the weekly boundary and refit.
- **`clock.set_timer_zoned(name, interval, start_time, ...)`** for recurring local times.
  Days, weeks, months and years follow the local calendar, and virtual clocks emit each
  due occurrence during advancement. Added in rc7, so it is new.
- **`clock.set_timer` / `clock.set_time_alert`** for fixed intervals or one-off times,
  delivered to `on_time_event` or a callback.

Refit logic can live in the `Strategy`, or in a separate `DataActor`, the component the
docs name for non-trading workflows.

Callbacks run synchronously on the event-processing thread and must return promptly;
blocking work is to be offloaded. **Inference:** in a backtest a long refit costs only wall
time, because the simulated clock waits. In live trading it would delay market data and
orders, so that rule applies there.

**Inference:** driving the refit from `on_bar` is the safest choice for reproducibility,
because it avoids any ordering question between a timer and a bar on the same timestamp.

**Unverified:** the order of a strategy timer and a data point with an identical timestamp,
and the literal span string for one week (the docs show `"1d"` and `"P1M"` only).

Sources (rc8):

- `REPO/docs/concepts/strategies.md` (Clock and timers)
- `REPO/python/nautilus_trader/common/__init__.pyi` (timer signatures)
- `REPO/docs/concepts/python.md` (user components, synchronous callbacks)
- `REPO/docs/concepts/backtesting/execution-flow.md`
- `REPO/crates/model/src/enums.rs`, `REPO/crates/model/src/data/bar.rs`
- `REPO/RELEASES.md` (rc7: `Clock.set_timer_zoned`)

## 4. Parquet as the source of a frozen snapshot

**What exists.** `ParquetDataCatalog` stores data as Parquet under one root, on a local path
or object store, queried through DataFusion. `BacktestNode` loads it per run through
`BacktestDataConfig`.

**It reads its own format, not arbitrary Parquet.** The catalog expects a fixed directory
layout, timestamp-range file names and Nautilus Arrow schemas, for example prices and sizes
as `Decimal128(38, 16)` and timestamps as `Timestamp(Nanosecond, "UTC")`. Queries read only
the canonical directories. Data must be written through writers such as `write_bars`,
`write_quote_ticks` and `write_instruments`; each call takes one identity, ordered by
`ts_init`. Wranglers exist (`BarDataWrangler`, `QuoteTickDataWrangler`).

**Nothing makes it a frozen snapshot.** The sources describe no snapshot ID, content hash or
immutability guarantee. The nearest protections:

- Overlapping writes raise `OSError`, unless `skip_disjoint_check=True`.
- `read_only` on `DataCatalogConfig` does not affect replay loading.
- Catalog operations rename, consolidate and delete files in place.

Identifying and protecting a snapshot therefore stays with windtunnel.

**Schema stability.** v2 schemas differ from v1, and `nautilus catalog migrate-parquet`
rewrites an old catalog into a separate new destination, leaving the source untouched.
**Inference:** a snapshot is tied to a format version, so the engine version belongs in
its metadata. Whether schemas change between RCs is **unverified**.

**Alternative to the catalog.** `BacktestEngine.add_data(data, ...)` takes model objects
directly, so **inference:** windtunnel could keep its own canonical Parquet format and
convert when a run starts. The catalog would then not be needed.

**Limits of `BacktestNode`.** Its catalog config does not support custom data or data
frames, and custom portfolio statistics need `BacktestEngine`. A catalog holding two
differing versions of one instrument ID fails at build.

Sources (rc8):

- `REPO/docs/concepts/data/catalog.md`
- `REPO/docs/how_to/migrate_parquet_catalog.md`, `REPO/docs/how_to/loading_external_data.py`
- `REPO/MIGRATION_V2.md` (catalogs, known limitations, backtest models)
- `REPO/python/nautilus_trader/persistence/__init__.pyi`, `REPO/python/nautilus_trader/backtest/__init__.pyi`

## 5. Daily borrow charge at a flat rate

**No built-in stock borrow fee was found.** What exists, and why it does not fit directly:

| Feature | What it does | Why not |
| ------- | ------------ | ------- |
| `allow_cash_borrowing` | Allows negative cash balances on cash accounts | Not a fee on short positions |
| `CfdSwapModule` | Signed daily long and short rates on settlement notional | Skips everything except `InstrumentClass::Cfd`; `Equity` is class `Spot` |
| `FXRolloverInterestModule` | FX rollover interest | FX only |
| Perpetual funding | Settles from `FundingRateUpdate` data | Part of the exchange, for perpetuals |

**Route that should work: a custom Python `SimulationModule`.**

```python
class SimulationModule:
    def pre_process(self, _data) -> None: ...
    def process(self, _ts_now: int, _context: SimulationModuleContext) -> list[Money] | None: ...
    def acknowledge(self, _outcomes) -> None: ...
    def log_diagnostics(self) -> None: ...
    def reset(self) -> None: ...
```

- Passed as `modules=[...]` to `BacktestVenueConfig` or `BacktestEngine.add_venue`.
- `process` runs once per timestamp, after commands have settled. The module has to limit
  itself to one charge per day.
- `SimulationModuleContext` is a read-only snapshot: venue, base currency, instruments,
  order books and open positions.
- Each returned `Money` is added to the balance, so a debit is negative. Returning `None`
  means "not ready" and applies nothing.
- State is shared if a Python object is reused, so each run needs a distinct instance. A
  failure in a hook puts the exchange in an error state until reset.

**Important limit.** Module adjustments go through `try_adjust_account`, which changes the
account balance and emits an account state. Funding, in contrast, also emits
`PositionAdjusted` and changes realized PnL. **Inference:** borrow cost would show in the
account balance but not in a position's realized PnL. windtunnel would have to record it
itself if it needs net PnL per position; `acknowledge` is the natural place.

**Inference:** with no data on a weekend the module is not called, so it must accrue calendar
days itself on the next call if the rate is per calendar day.

**Shorting prerequisite.** On a cash account, backtests reject an equity sell larger than
the long inventory, so shorting needs a `MARGIN` account. An omitted `default_leverage`
means 10x on margin accounts; `Decimal(1)` gives unleveraged behavior.

**Alternative:** model the instruments as `Cfd` and use `CfdSwapModule` with a negative
`short_rate`. It books on weekdays with a configurable triple-roll day, and would change
the instrument class.

**Unverified:** whether `BacktestResult` statistics (`stats_pnls`, `stats_returns`) include
module adjustments, and how margin behaves for a short `Equity` whose `margin_init` defaults
to 0.

Sources (rc8):

- `REPO/docs/concepts/backtesting/simulation-modules.md`, `REPO/docs/concepts/backtesting/execution-flow.md`
- `REPO/docs/concepts/backtesting/accounts-and-margin.md`
- `REPO/docs/concepts/accounting.md` (simulated short-selling checks)
- `REPO/docs/concepts/instruments/equity.md`
- `REPO/crates/backtest/src/python/modules.rs`
- `REPO/crates/backtest/src/modules/cfd_swap.rs` (class check at line 234)
- `REPO/crates/backtest/src/exchange.rs` (`try_adjust_account_balance`, `process_modules`)
- `REPO/crates/backtest/src/config.rs` (`allow_cash_borrowing`)
- `REPO/python/nautilus_trader/backtest/__init__.pyi`
- `REPO/MIGRATION_V2.md` (backtest models and settlement)

## 6. Fill convention: decide on close t, fill at open t+1

**Not native.** The bar execution doc states it directly:

> The engine does not provide a native next-bar-open fill mode. A strategy can form a signal
> from a completed prior bar without look-ahead. But the engine processes the next bar's open
> before it dispatches that bar. If a strategy uses the current bar's open from its `on_bar`
> callback, it introduces look-ahead. With bar-only data, latency normally causes settlement
> against a later book state, not the next open.

What happens with bars only:

- **No latency model:** bar t's four OHLC points run first, then `on_bar(t)`. An order from
  that callback settles immediately against the book at bar t's **close**.
- **With a latency model:** the first bar at or after arrival completes its OHLC sweep before
  the order settles, so the order sees bar t+1's **close**.
- **`TimeInForce.AT_THE_OPEN`:** the enum value exists, but the matching engine rejects
  market and limit orders using it as "not currently supported".

Custom fill models do not change this on their own. Their hooks decide limit eligibility,
slippage and liquidity at a fill, not when an order settles.

**Workaround (inference, not run).** Give the open its own market event. The docs state that
each data point is processed in three phases: the exchange updates the book, strategies get
the data, and venues settle new commands against the current market. So:

1. Venue with `book_type=L1_MBP` and `bar_execution=False`, so bars reach strategies but do
   not drive matching.
2. For each day, add a `QuoteTick` at the open, built from the bar's open, plus a `QuoteTick`
   at the close to keep the book marked. Bars keep `ts_init` at the close of the interval.
3. `on_bar(t)` decides and stores the target. Then either:
   - **A:** `on_quote` at the open of t+1 submits the market order, which settles in the same
     timestamp against that quote; or
   - **B:** submit from `on_bar(t)` with a small `StaticLatencyModel`. The docs say quote or
     trade ticks can release a delayed order against the book state they establish. Any
     non-snapshot timer firing overnight would release it early against the close book.

Things to handle with this approach:

- With L1 books, an eligible market order beyond the displayed size has its residual filled
  one tick worse. The synthetic quote needs a large enough size, or `BestPriceFillModel`
  (unlimited size at best bid and ask).
- A quote with bid equal to ask means no spread. Spread and slippage become a separate
  modeling decision.
- This puts two synthetic quotes per day into the run, derived from the snapshot.

**Unverified:** the whole workaround; in particular, that `bar_execution=False` keeps daily
bars out of the book, since the book-type table lists `Bar` as updating L1 without that
qualifier. This is the most important point to prove in the spike.

Sources (rc8):

- `REPO/docs/concepts/backtesting/bar-execution.md` (quote from "Next-bar-open fills and look-ahead")
- `REPO/docs/concepts/backtesting/execution-flow.md`
- `REPO/docs/concepts/backtesting/data-and-venues.md`
- `REPO/docs/concepts/backtesting/fill-prices-and-matching.md`, `REPO/docs/concepts/backtesting/fill-models.md`
- `REPO/crates/execution/src/matching_engine/mod.rs` (`process_market_order` line 4164, `process_limit_order` line 4198)

## 7. Intraday and live trading

**Both remain possible.** This satisfies the map's "must not be ruled out" criterion.

- **Intraday:** backtests take quotes, trades, order book data and bars from millisecond to
  year aggregation, on L1, L2 or L3 books.
- **Live:** `LiveNode` with `run()` or `run_async()`. The README lists adapters as `stable`,
  among them Interactive Brokers, Databento, Binance and Bybit.
- **Same code:** "The same strategy source can run in backtest and live environments." The
  docs list what still differs: venue rules, transport failures, timing, persistence, external
  activity and reconciliation.
- **Caveat:** RCs are not recommended for production, "such as live trading controlling real
  capital". `MIGRATION_V2.md` lists remaining limitations, mostly in live infrastructure.

**Inference:** the section 6 workaround is specific to backtests with bars. A live or intraday
run would not use synthetic quotes, so it belongs behind our interface rather than in strategy
logic.

Sources (rc8):

- `REPO/README.md`, `REPO/docs/concepts/strategies.md`, `REPO/docs/concepts/live.md`
- `REPO/docs/concepts/backtesting/data-and-venues.md`
- `REPO/MIGRATION_V2.md` (known limitations)

## 8. License

**`LGPL-3.0-only`** for v2: stated in `python/pyproject.toml` and in PyPI's `license_expression`
for rc8, and the `LICENSE` file is the LGPL v3 text. GitHub reports `LGPL-3.0`. The v1 metadata
differs: PyPI lists `1.231.0` as `LGPL-3.0-or-later`.

**Reading of the text, not legal advice.** A program using the library through its interface
is an "Application" (section 0). Section 4 sets the conditions for conveying a Combined Work.
Those conditions are tied to conveying; whether anything about windtunnel's use amounts to
conveying has not been assessed. No legal review was done.

Sources (rc8):

- `REPO/LICENSE`, `REPO/python/pyproject.toml`
- https://pypi.org/pypi/nautilus_trader/2.0.0rc8/json
- https://pypi.org/pypi/nautilus_trader/json (1.231.0 metadata)

## 9. Shape of the Strategy class

```python
from nautilus_trader.config import StrategyConfig
from nautilus_trader.trading import Strategy


class MyStrategy(Strategy):
    def __init__(self, config: MyConfig) -> None:
        super().__init__(config)  # plain state only

    def on_start(self) -> None:
        ...  # subscribe, set timers

    def on_bar(self, bar: Bar) -> None:
        order = self.order_factory.market(instrument_id, order_side, quantity)
        self.submit_order(order)
```

- **Base:** `nautilus_trader.trading.Strategy`, a PyO3 class built on `DataActor` plus order
  management. The supported Python contract is the generated stubs; attributes absent from
  them are not part of it.
- **Inversion of control:** the engine calls us. Handlers are optional `on_*` methods:
  lifecycle (`on_start`, `on_stop`, `on_reset`, `on_save`, `on_load`, ...), data (`on_bar`,
  `on_quote`, `on_trade`, `on_data`, ...), time (`on_time_event`), and order and position events
  (`on_order_filled`, `on_position_opened`, ...).
- **Commands are imperative side effects:** `submit_order`, `submit_order_list`, `modify_order`,
  `cancel_order`, `cancel_all_orders`, `close_position`, `close_all_positions`. Handlers return
  nothing.
- **Runtime access:** `clock`, `cache`, `portfolio`, `order_factory`, `log`. The first four raise
  `RuntimeError` until the strategy is registered, so system work belongs in `on_start`.
- **Config:** `StrategyConfig` is a Rust/PyO3 type. Custom fields use keyword-only `__init__`
  arguments, `**_kwargs` for base keywords and a no-argument `super().__init__()`. Annotated
  fields as in v1 do not carry over.
- **Registration:** `BacktestEngine.add_strategy(strategy)`,
  `BacktestNode.add_strategy(run_config_id, strategy)` or `ImportableStrategyConfig`.
- **Values:** typed model objects (`Price`, `Quantity`, `Money`). `Equity` allows whole shares
  only, and the `RiskEngine` denies finer quantities.

**Inference on wrapping:** it looks straightforward. One adapter subclass of `Strategy` can hold
our own strategy object, translate `on_bar` and fill events into our interface, and turn returned
decisions into `order_factory` and `submit_order` calls. Keeping Nautilus types out of our
strategies is what limits the impact of RC breakage. The adapter is also where the open-fill
logic from section 6 could sit.

**Relevant for sweeps.** Concurrent `BacktestNode` or `LiveNode` instances in one process are not
supported, because their runtime state is not isolated. Parallel runs need separate processes.

Sources (rc8):

- `REPO/docs/concepts/strategies.md`, `REPO/docs/concepts/python.md`
- `REPO/python/nautilus_trader/trading/__init__.pyi` (`class Strategy`)
- `REPO/python/nautilus_trader/common/__init__.pyi` (`OrderFactory.market`)
- `REPO/python/nautilus_trader/backtest/__init__.pyi`
- `REPO/python/tests/strategies/ema_cross.py` (v2 strategy and config example)
- `REPO/MIGRATION_V2.md` (Python config subclasses)
- `REPO/docs/concepts/instruments/equity.md`

## Open for the spike

Ordered by how much each could change the decision.

1. Does the section 6 workaround fill at open t+1, with `bar_execution=False` keeping daily bars
   out of the book? Verify with a small hand-checkable case.
2. Does a custom `SimulationModule` debit daily as expected, and do `BacktestResult` statistics
   include it?
3. How does a short `Equity` behave on a margin account with unit leverage?
4. Does rc8 install and import on our machine under Python 3.14?
5. Are repeated runs on the same data identical?
6. What is the order of a timer and a data point on the same timestamp, if timers are used?
7. Does the catalog schema change between RCs? This matters only if the catalog is used.

Separate decisions for the owner: raising the Python floor to 3.13, and pinning an exact RC
(`==2.0.0rc8`) for as long as v2 is not final. Whether windtunnel's use needs a license review is
also open.
