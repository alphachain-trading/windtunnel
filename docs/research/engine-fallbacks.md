# Engine fallback facts: zipline-reloaded and a lean own engine

Research for [#13](https://github.com/alphachain-trading/windtunnel/issues/13), part of
the map [#3](https://github.com/alphachain-trading/windtunnel/issues/3). It supplies
facts for the engine decision in case NautilusTrader v2 fails its spike. It makes no
recommendation.

- **Retrieved:** 2026-11-05.
- **Applies to:** zipline-reloaded **3.2.1** (tag `3.2.1`, uploaded to PyPI 2026-10-25)
  unless a line says otherwise.
- **Method:** reading of PyPI metadata, release notes, repository source and docs at the
  tag, and upstream CI logs. **Nothing was installed or run.** Statements about runtime
  behavior come from reading the code. Findings marked *inferred* are conclusions from
  that reading, not statements made by a source.

## Summary

| Criterion | zipline-reloaded 3.2.1 | Status |
| --- | --- | --- |
| Maintenance status | Active, but compatibility and critical bug fixes only; new features go to ML4T Backtest | Maintained, feature-frozen |
| Python versions | 3.11 to 3.14; `bcolz-zipline` has no wheel above 3.12, so 3.13 and 3.14 compile it from source | Met, with a build caveat |
| Two time loops | `schedule_function` with `date_rules.week_start` and `every_day` | Met, built in |
| Parquet snapshot | No Parquet support; a custom ingest converts it to a bcolz bundle, which rounds prices to 3 decimals | Only through conversion |
| Daily borrow charge | Not provided; workarounds exist, none documented for this use | Not met natively |
| Fill convention (close t, open t+1) | Default is close t+1; open t+1 needs a custom `SlippageModel` | Met through an extension point |
| Intraday, live not ruled out | Minute bars built in; no broker or live path upstream | Intraday met; live absent |
| License | Apache-2.0 | Met |

## zipline-reloaded

### Maintenance status

- The maintainer states that Zipline gets "bug, security and compatibility fixes" and
  that new feature development focuses on ML4T Backtest, which is recommended for
  evaluation on new projects.
  [README at 3.2.1](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/README.md); 3.2.1 repeats this as "compatibility and critical bug
  maintenance" ([release notes](https://github.com/stefan-jansen/zipline-reloaded/releases/tag/3.2.1)).
- Recent PyPI uploads: 3.1 (2024-09-26), 3.1.1 (2025-07-19), 3.2.0 (2026-10-18),
  3.2.1 (2026-10-25). That is a gap of about 15 months before 3.2.0.
  [PyPI](https://pypi.org/project/zipline-reloaded/#history)
- The repository is not archived. Last push 2026-11-02, 2 open issues and PRs, about
  2,000 stars. The 15 latest commits on `main` are by Stefan Jansen or dependabot.
  [Repository](https://github.com/stefan-jansen/zipline-reloaded/commits/main), API read
  2026-11-05.
- PyPI classifier: `Development Status :: 4 - Beta`.
  [PyPI JSON](https://pypi.org/pypi/zipline-reloaded/json)
- 3.2.0 corrected accounting defects (short-position stock dividends, reverse splits
  with partial fills, signed fractional short cash) and warns that results of affected
  backtests can change.
  [3.2.0 release notes](https://github.com/stefan-jansen/zipline-reloaded/releases/tag/3.2.0)
- CI: the run on the 3.2.1 commit passed all three Python 3.14 jobs
  ([run 40218944638](https://github.com/stefan-jansen/zipline-reloaded/actions/runs/40218944638)).
  A scheduled run on the same commit, 2026-10-31, failed in 12 jobs
  ([run 41213375871](https://github.com/stefan-jansen/zipline-reloaded/actions/runs/41213375871)).
  In the one log read (3.14 on Ubuntu), a single test failed,
  `test_risk.py::TestRisk::test_algorithm_sharpe`, with 3,252 passed. The following
  push run on `main` passed. In the latest run, 2026-11-02, the only job that did not
  succeed was a cancelled 3.11 macOS job.

### Supported Python versions

- `requires-python` is `>=3.11,<3.15`, with classifiers for 3.11 to 3.14. Python 3.15
  and pandas 3 are excluded; 3.14 needs pandas `>=2.3.3,<3.0` and NumPy `>=2.3.3`.
  [pyproject.toml](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/pyproject.toml), [3.2.1 release notes](https://github.com/stefan-jansen/zipline-reloaded/releases/tag/3.2.1)
- 3.2.1 ships cp311 to cp314 wheels for Linux x86-64 (glibc), macOS x86-64 and arm64,
  and Windows x86-64. There are no Linux arm64 or musl wheels.
  [PyPI files](https://pypi.org/project/zipline-reloaded/#files)
- **Build caveat:** the hard dependency `bcolz-zipline` (latest 1.13.0, 2025-05-31) has
  wheels for cp39 to cp312 only, so on 3.13 and 3.14 pip builds it from the sdist.
  [PyPI JSON](https://pypi.org/pypi/bcolz-zipline/json). The upstream 3.14 Ubuntu job
  shows exactly this: it downloaded `bcolz_zipline-1.13.0.tar.gz` and built a
  `cp314-linux_x86_64` wheel
  ([job log](https://github.com/stefan-jansen/zipline-reloaded/actions/runs/40218944638/job/121246097796)).
  A compiler toolchain is therefore needed on 3.14. *Inferred:* the dependency's release
  pace, not Zipline's, may limit future Python support.
- **Stale docs:** the README and `install.rst` at the tag still say 3.14 "requires the
  development source until the next release is published". The release notes and the
  published cp314 wheels contradict this, and they are treated as authoritative here.
  [install.rst](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/docs/source/install.rst)
- windtunnel's minimum (3.12) and its venv (3.14) both fall in the supported range.

### Two time loops (weekly refit, daily trading)

- `schedule_function` takes a date rule. `date_rules.week_start(days_offset)` and
  `week_end(days_offset)` fire on the n-th first or last *trading* day of the ISO week,
  so holiday weeks are handled by the calendar.
  [events.py L464, L662, L676](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/utils/events.py#L464)
- In daily mode the time rule is ignored: both loops fire in the single bar of the
  session. [algorithm.py L926-L932](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/algorithm.py#L926)
- Order inside a bar: `handle_data` is prepended, and scheduled functions then run in
  registration order, so a refit registered first runs before daily trading on the same
  day. [algorithm.py L376-L383](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/algorithm.py#L376),
  [EventManager](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/utils/events.py#L171)
- There are not two separate loops: both are callbacks on one clock. Model state between
  refits lives on the `context` object.

### Parquet snapshot as data source

- There is no Parquet support. `parquet` and `pyarrow` have 0 occurrences across `src/`,
  `docs/source/` and `pyproject.toml` at the tag (control term `slippage`: 179).
  Neither `pyarrow` nor `fastparquet` is a dependency, so windtunnel would have to add
  one. [PyPI JSON](https://pypi.org/pypi/zipline-reloaded/json)
- Supported route: a registered bundle with a custom `ingest` function, which may read
  anything and pushes the data to the writers it receives.
  [bundles.rst](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/docs/source/bundles.rst), [core.py L254](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/data/bundles/core.py#L254)
- That route converts rather than reads the snapshot. The bundle lands in bcolz and
  SQLite files under `$ZIPLINE_ROOT/data/<bundle>/<timestamp>`.
  [core.py L69-L88](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/data/bundles/core.py#L69)
- **The conversion is lossy.** Daily prices are stored as `uint32` of `price * 1000`,
  rounded, so prices keep 3 decimals. Out-of-range values are zeroed out or raise,
  depending on `invalid_data_behavior`.
  [bcolz_daily_bars.py L345](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/data/bcolz_daily_bars.py#L345)
- Bundle identity is an ingestion timestamp, and `--bundle-timestamp` selects the latest
  ingestion at or before the given time.
  [bundles.rst](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/docs/source/bundles.rst) *Inferred:* this does not provide content
  identity or immutability, so the frozen snapshot's guarantees (#6) would stay with
  windtunnel and would have to cover the conversion step.
- `run_algorithm` always loads a bundle, and it has no parameter for a data portal.
  [run_algo.py L304](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/utils/run_algo.py#L304)
- An `InMemoryDailyBarReader` exists that takes DataFrames per field and checks
  calendar alignment, which could avoid bcolz by building `DataPortal` and
  `TradingAlgorithm` directly.
  [in_memory_daily_bars.py](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/data/in_memory_daily_bars.py)
  **Unverified:** whether this works end to end; no documentation of the path was found.
- Bars must fit a trading calendar (`exchange_calendars`; default `XNYS`).
  [run_algo.py](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/utils/run_algo.py)

### Daily borrow charge at a flat rate

- No borrow model exists. The only occurrence of `borrow` in `src/` and `docs/source/`
  is a comment on dividends owed by shorts.
- The commission model cannot do it: commissions are computed only per fill.
  [simulation_blotter.py `get_transactions`](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/finance/blotter/simulation_blotter.py#L370)
- `capital_changes` is the wrong tool. `Ledger.capital_change` adds to cash and to
  `portfolio_value` together, so `update_portfolio` sees no PnL and the charge would
  be missing from returns. The changes are also a dict keyed by time, known before the
  run, while a borrow charge depends on positions, and `run_algorithm` does not expose
  the parameter.
  [ledger.py L609, L686](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/finance/ledger.py#L609),
  [algorithm.py L232](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/algorithm.py#L232)
- Workable paths, none documented for this use and none run:
  - `context.metrics_tracker.process_commission({"asset": ..., "cost": ...})` from a
    daily scheduled function. `context` is the algorithm itself
    ([algorithm.py L424](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/algorithm.py#L424)). This goes through
    `_cash_flow`, so PnL and returns do reflect it. Side effect: it shifts the
    position's cost basis.
    [ledger.py L551](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/finance/ledger.py#L551),
    [position.py L161](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/finance/position.py#L161)
  - A custom blotter (public `blotter` parameter of `run_algorithm`) whose
    `get_transactions` adds commission entries on each bar.
  - A custom metric's `start_of_session(ledger, ...)` hook. The docs present `ledger`
    for looking up values, so writing through it goes beyond the documented use.
    [risk-and-perf-metrics.rst](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/docs/source/risk-and-perf-metrics.rst)
- In all cases the result has no separate borrow line; windtunnel would have to record
  it itself.

### Fill convention (decide on close t, fill at open t+1)

- Decision time matches: in daily mode there is one bar per session, timestamped at the
  last minute, and `data.current` resolves to that session, so `handle_data` sees bar t
  including its close.
  [algorithm.py L481](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/algorithm.py#L481),
  [_protocol.pyx L166](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/_protocol.pyx#L166)
- Default fill: **close of t+1**, not open. The simulator processes open orders at the
  start of each bar, before `handle_data`, so an order from bar t fills in bar t+1.
  [tradesimulation.py L127, L141](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/gens/tradesimulation.py#L127)
- The default equity model is `FixedBasisPointsSlippage` (5 bp from the close, fills
  capped at 10% of bar volume), with `PerShare` commission. The remainder of a capped
  order stays open, because the default cancel policy is `NeverCancel`.
  [slippage.py L603](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/finance/slippage.py#L603),
  [simulation_blotter.py](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/finance/blotter/simulation_blotter.py),
  [blotter.py L23](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/finance/blotter/blotter.py#L23)
- Open t+1 in daily mode needs a custom `SlippageModel`, the documented extension point
  (subclass, implement `process_order`, install with `set_slippage`), returning the
  bar's `open`. [slippage.py L81](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/finance/slippage.py#L81),
  [algorithm.py L1478](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/algorithm.py#L1478)
- Constraints on that model, read from `SlippageModel.simulate`: a bar with zero volume
  or a missing close skips the fill, and the transaction carries the timestamp of the
  t+1 bar, which is the session's last minute, not its open.
  [slippage.py L160](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/finance/slippage.py#L160)
- The model sees the whole t+1 bar, including close and volume. *Inferred:* nothing in
  the engine stops a custom model from using them, so the causality contract (#5) would
  have to be enforced in windtunnel's model.
- Orders cannot be placed in `before_trading_start`, so there is no pre-open order path.
  [algorithm.py L1216](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/algorithm.py#L1216)
- **Unverified by execution:** the custom model was not run.

### Intraday and live not ruled out

- Intraday: `data_frequency` is `daily` or `minute`, with a minute clock and a minute
  bar writer. Nothing below one minute exists.
  [algorithm.py L171](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/algorithm.py#L171)
- `before_trading_start` is fixed at 08:45 US/Eastern in the clock, marked `FIXME
  generalize`. [algorithm.py L522](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/algorithm.py#L522)
- Live: no broker integration or live clock exists upstream. No file path at the tag
  matches `broker`, `live`, `realtime` or `ib_`. What remains are hooks, such as
  `broker_order_id` on orders and `override_account_fields` for a "broker blotter".
  [ledger.py L742](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/src/zipline/finance/ledger.py#L742)
- Upstream issue [#81](https://github.com/stefan-jansen/zipline-reloaded/issues/81)
  (2022, closed) asks for a live trading example; the answer is "There isn't", with a
  pointer to forks.
- Those forks look dormant by last push:
  [zipline-live](https://github.com/zipline-live/zipline) 2023-03-09,
  [zipline-broker](https://github.com/hotchilianalytics/zipline-broker) 2022-02-03,
  [zipline-trader](https://github.com/shlomiku/zipline-trader) 2023-12-25.
  **Unverified:** whether any works with 3.2.1.
- *Inferred:* live trading is not technically excluded, since the blotter is pluggable,
  but it would be windtunnel's own work, and upstream's feature freeze makes it unlikely
  to arrive there.

### License

- Apache-2.0: PyPI `license_expression`, the [LICENSE](https://github.com/stefan-jansen/zipline-reloaded/blob/3.2.1/LICENSE) file and GitHub's
  detection agree.
- `bcolz-zipline` is BSD by classifier.
  [PyPI JSON](https://pypi.org/pypi/bcolz-zipline/json)
  **Unverified:** the licenses of the other transitive dependencies.

## Lean own engine: what it would have to implement

This lists obligations per criterion, not a design. Items in the snapshot, causality and
run-result areas depend on the open tickets named.

| Criterion | It would have to implement |
| --- | --- |
| Maintenance status | Everything is owned by this project, with no upstream for fixes. It needs its own correctness evidence under the map's rule of validation without an oracle: synthetic data with known answers, hand-verifiable cases, golden runs. |
| Python versions | Run on the project range (3.12 and up, including 3.14). The only external limit is what its dependencies support. |
| Two time loops | A clock over the sessions of a trading calendar; a daily event; a weekly event with a defined rule for holiday weeks; a defined order of refit and trading on the same day; state that survives between refits. |
| Parquet snapshot | Read the snapshot directly, with schema validation, verification of its identity (#6), and a defined treatment of missing bars and of corporate actions (raw or adjusted prices). No conversion step is needed. |
| Daily borrow charge | Signed positions; a cash ledger; a daily charge of flat rate times short market value, with defined valuation price, day count (sessions or calendar days, so weekends are settled) and charge time; a separate cost line in the run result (#10). |
| Fill convention | Order intake at decision time; matching against the open of t+1; rules for a missing open, halts and delisting; enforcement of what a strategy may see at decision time (#5). Commission and slippage depth is still open on the map. |
| Intraday, live not ruled out | Avoid assumptions that exclude them: timestamps rather than dates as event keys, no hard-coded daily bar frequency, and order generation kept apart from fill simulation. The map forbids an abstraction for them in the interface, so this is a constraint, not a feature. |
| License | Own code, under the license the owner chooses; a license check of dependencies only. |

Implied by these criteria and not free of charge: portfolio valuation at each session,
the treatment of splits and dividends on open positions (including dividends owed by
shorts), and at least the one Stage 1 metric. Zipline's 3.2.0 fixes in short-position
accounting show that these areas are where errors arise.

## Outside the ticket

The maintainer points new projects to
[ML4T Backtest](https://github.com/ml4t/backtest) (MIT by GitHub's detection, last push
2026-11-02). Its
[migration guide](https://www.ml4trading.io/docs/backtest/user-guide/migrate-from-zipline/)
says that `NEXT_BAR` market orders "fill at the next AAPL bar's open". It is not on the
map as a candidate and was not evaluated against these criteria.

## Unverified

- All runtime behavior above: nothing was installed or run. This covers the custom
  open-fill model and every borrow workaround.
- Installing 3.2.1 on the project's Python 3.14 here, including the `bcolz-zipline`
  source build.
- The `InMemoryDailyBarReader` path through `DataPortal` and `TradingAlgorithm`.
- The cause of the failed scheduled CI run of 2026-10-31; only one of 12 failed job logs
  was read.
- Licenses of transitive dependencies other than `bcolz-zipline`.
- Compatibility of the live-trading forks with 3.2.1.
- The hosted docs at <https://zipline.ml4trading.io> were not compared with the `.rst`
  sources at the tag.
