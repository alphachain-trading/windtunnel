"""Pairs trading from A to Z: yfinance snapshot, run, artifacts and HTML report.

Run it directly (`python demos/pairs_trading_report.py`, or Ctrl+F5 in PyCharm). It
builds a snapshot of V and MA on XNYS from yfinance once and reuses it on later starts,
runs the strategy `PairsTrading` on it, and prints the snapshot ID, the run outcome, the
total net PnL, the first and last row of `equity_curve`, the run directory and the path
of the HTML report under `<run dir>/reports/`. Open that file in a browser; opening it
fetches the favicon of the QuantStats template from `qtpylib.io`. The report has no
benchmark and a risk-free rate of 0.

It needs the extras `windtunnel[yfinance]` and `windtunnel[report]`, and network on the
first start.

The results are not a basis for decisions. The demo shows that the pipeline works on
real data, not that the strategy is good; its parameters were fixed before any result and
are not tuned.

Why this pair: V and MA run closely related businesses, both are listed on XNYS, and both
moved to Financials in the 2023 GICS change, so they share a liquid sector ETF (XLF), of
which they are a small enough part to leave it usable as a sector proxy. The ETF is not in
this demo's snapshot.

Why this period: the run covers the ten calendar years 2016 to 2025, so the report spans
years. The history starts with the fourth quarter of 2015, more than the `hedge.lookback`
sessions the refit at the first session of the period needs. A longer period does not
mean many trades: an open intent keeps the fitted state of its entry and there is no
stop-loss, so one can stay open for years.

To adapt it, copy the file and change the snapshot request or the run config. The pair
appears twice, as `instruments` and as the strategy's parameter `pair`. The cost values
are those of `demos/first_run.py`.

The demo uses the normal data root (ADR 0002, Data root). Its snapshot and its download
cache are kept; Yahoo data stays local and is for personal use only, so do not share the
snapshot or the report. Running it again with unchanged code is a repeat run (ADR 0006,
Repeat runs): it reports `reproduced`, the first run reports `new`, and the report is
written again. Everything here uses only the public windtunnel API.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from windtunnel.analysis import read_equity_curve
from windtunnel.importers import build_yfinance_snapshot
from windtunnel.kernel import (
    ComponentConfig,
    FillConvention,
    InitialCapital,
    Instrument,
    PriceField,
    RefitSchedule,
    RunConfig,
    Session,
    StrategyEntry,
)
from windtunnel.report import write_report
from windtunnel.run import configure_console_logging, resolve_data_root, run
from windtunnel.snapshot import SnapshotRequest, YfinanceParameters, find_snapshot

V, MA = Instrument("V"), Instrument("MA")
# The snapshot starts at the history start; the run's period starts later.
HISTORY_START = Session(date(2015, 10, 1))
PERIOD_START = Session(date(2016, 1, 4))
PERIOD_END = Session(date(2025, 12, 31))


def snapshot_request() -> SnapshotRequest:
    return SnapshotRequest(
        instruments=(V, MA),
        period_start=HISTORY_START,
        period_end=PERIOD_END,
        exchange="XNYS",
        source_parameters=YfinanceParameters(),
    )


def run_config(snapshot_id: str) -> RunConfig:
    return RunConfig(
        config_schema_version=1,
        snapshot_id=snapshot_id,
        instruments=(V, MA),
        history_start=HISTORY_START,
        period_start=PERIOD_START,
        period_end=PERIOD_END,
        fill_convention=FillConvention(1, PriceField.OPEN),
        backend="native",
        initial_capital=InitialCapital(Decimal("100000.00"), "USD"),
        strategies=(
            StrategyEntry(
                id="pairs",
                component="windtunnel.components.strategy:PairsTrading",
                refit_schedule=RefitSchedule.LAST_SESSION_OF_ISO_WEEK,
                params={
                    # The first instrument is the reference leg of the spread.
                    "pair": ("V", "MA"),
                    "hedge": {"kind": "ols", "lookback": 60, "min_observations": 60},
                    "z_score": {"kind": "frozen"},
                    "entry_conditions": ({"kind": "z_threshold", "entry_z": Decimal("2.0")},),
                    "exit_z": Decimal("0.5"),
                    # No exit besides the z-score exit; TOML writes `exits = []`.
                    "exits": (),
                },
            ),
        ),
        portfolio_construction=ComponentConfig(
            "windtunnel.components.portfolio_construction:EqualSize",
            {"gross_notional": "10000"},
        ),
        risk_manager=ComponentConfig("windtunnel.components.risk_manager:PassThrough", {}),
        # Regulatory fees are 0 on purpose, as in demos/first_run.py.
        commission=ComponentConfig(
            "windtunnel.components.commission:IbkrFixed",
            {
                "per_share": "0.005",
                "min_per_order": "1.00",
                "max_pct_of_trade_value": "0.01",
                "sec_fee_rate_on_sale_value": "0",
                "taf_rate_per_share_sold": "0",
                "taf_max_per_trade": "0",
                "cat_rate_per_share": "0",
            },
        ),
        borrow=ComponentConfig(
            "windtunnel.components.borrow:FlatBorrow",
            {"borrow_rate_annual": "0.003", "day_count": "ACT/360"},
        ),
        slippage=ComponentConfig("windtunnel.components.slippage:FixedBpsSlippage", {"bps": "2"}),
    )


def main() -> None:
    configure_console_logging()
    data_root = resolve_data_root()
    data_root.snapshot_store.mkdir(exist_ok=True)

    request = snapshot_request()
    snapshot_id = find_snapshot(data_root.snapshot_store, request)
    if snapshot_id is None:
        snapshot_id = build_yfinance_snapshot(
            data_root.snapshot_store, data_root.download_cache, request
        )

    # A failed run is not caught: its traceback is printed once and the script exits
    # non-zero.
    completed = run(run_config(snapshot_id), data_root=data_root.path)
    report = write_report(completed.run_dir)

    print(f"snapshot ID: {snapshot_id}")
    print(f"run outcome: {completed.outcome}")
    print(f"total net PnL: {completed.performance_metrics.total_net_pnl}")
    rows = read_equity_curve(completed.run_dir)
    for name, row in (("first", rows[0]), ("last", rows[-1])):
        print(
            f"equity_curve {name} row: session {row.session}, equity {row.equity}, "
            f"daily return {row.daily_return}"
        )
    print(f"run directory: {completed.run_dir}")
    print(f"report: {report}")


if __name__ == "__main__":
    main()
