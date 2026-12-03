"""First run: one run end to end on a synthetic snapshot.

Run it directly (`python demos/first_run.py`, or Ctrl+F5 in PyCharm). It builds a
synthetic snapshot with moving prices (open != close) once and keeps it, runs a
strategy defined in this file through the native backend with EqualSize and
PassThrough and the cost values of ADR 0004's example, and prints the result tables,
the total net PnL, the run outcome and where the run result and the run log are.

All tickers and prices are invented; the exchange is the fictitious `SYNTH`.

To adapt it, copy the file and change the snapshot request, the strategy or the run
config. Everything here uses only the public windtunnel API.

The demo uses the normal data root (ADR 0002, Data root). Its snapshot is built once and
reused. Running it again with unchanged code is a repeat run (ADR 0006, Repeat runs):
Run runs it in full, compares fingerprints and reports the run outcome `reproduced`; the
first run reports `new`.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping, Sequence
from datetime import date, time
from decimal import Decimal
from pathlib import Path

from windtunnel.kernel import (
    ComponentConfig,
    FillConvention,
    InitialCapital,
    Instrument,
    ParamValue,
    PriceField,
    RefitSchedule,
    RunConfig,
    Session,
    StrategyEntry,
    TraceSchema,
)
from windtunnel.persistence import read_run_result
from windtunnel.run import configure_console_logging, resolve_data_root, run
from windtunnel.snapshot import (
    Bar,
    CalendarParameters,
    ExplicitParameters,
    SnapshotRequest,
    SyntheticParameters,
    build_snapshot,
    find_snapshot,
)
from windtunnel.strategy_interface import (
    DecisionContext,
    Intent,
    Leg,
    OpenIntent,
    PriceBasis,
    RefitContext,
)

DEMO = Path(__file__).stem

AAA, BBB = Instrument("AAA"), Instrument("BBB")
# Monday to Friday; the first session is history only.
SESSIONS = tuple(Session(date(2026, 3, day)) for day in (2, 3, 4, 5, 6))

# (open, close) per session; the open differs from the close, so the fill price (next
# session's open) and the mark price (close) differ.
PRICES: Mapping[Instrument, tuple[tuple[float, float], ...]] = {
    AAA: ((9.00, 9.50), (9.80, 10.00), (10.20, 10.50), (10.40, 11.00), (11.10, 10.80)),
    BBB: ((21.00, 20.50), (20.20, 20.00), (19.80, 19.50), (19.60, 19.00), (18.90, 19.20)),
}


class LongShortStrategy:
    """Opens one long intent on AAA and one short intent on BBB at its first decision.

    It takes no parameters. Run calls `normalize_params` on the class before it computes
    the run config ID, then builds it as `LongShortStrategy(normalized params)`.
    """

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        if params:
            raise ValueError(f"LongShortStrategy takes no parameters, got {sorted(params)}")
        return {}

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        self.normalize_params(params)
        self._opened = False

    @property
    def price_basis(self) -> PriceBasis:
        return PriceBasis.SPLIT_ADJUSTED

    @property
    def min_history(self) -> int:
        return 1

    @property
    def required_instruments(self) -> frozenset[Instrument]:
        """AAA and BBB, the instruments of its two intents; Run checks them against the universe."""
        return frozenset({AAA, BBB})

    @property
    def trace_kinds(self) -> Mapping[str, TraceSchema]:
        """None: it writes no trace records."""
        return {}

    def refit(self, ctx: RefitContext) -> None:
        """No fitted state, so nothing to refit; the run config states `never`."""

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        if self._opened:
            return ()
        self._opened = True
        return (
            OpenIntent("long", (Leg(AAA, 1.0),), 1.0, None),
            OpenIntent("short", (Leg(BBB, -1.0),), 1.0, None),
        )


def snapshot_request() -> SnapshotRequest:
    bars = tuple(
        Bar(
            instrument=instrument,
            session=session,
            open=open_,
            high=max(open_, close),
            low=min(open_, close),
            close=close,
            volume=1000.0,
        )
        for instrument, path in PRICES.items()
        for session, (open_, close) in zip(SESSIONS, path, strict=True)
    )
    return SnapshotRequest(
        instruments=(AAA, BBB),
        period_start=SESSIONS[0],
        period_end=SESSIONS[-1],
        exchange="SYNTH",
        source_parameters=SyntheticParameters(
            generator="explicit",
            seed=0,
            generator_parameters=ExplicitParameters(
                calendar=CalendarParameters(
                    sessions=SESSIONS,
                    open_time=time(9, 30),
                    close_time=time(16, 0),
                    timezone="America/New_York",
                ),
                bars=bars,
                dividends=(),
                splits=(),
                instrument_attributes={AAA: {"currency": "USD"}, BBB: {"currency": "USD"}},
            ),
        ),
    )


def run_config(snapshot_id: str) -> RunConfig:
    return RunConfig(
        config_schema_version=1,
        snapshot_id=snapshot_id,
        instruments=(AAA, BBB),
        history_start=SESSIONS[0],
        period_start=SESSIONS[1],
        period_end=SESSIONS[-1],
        fill_convention=FillConvention(1, PriceField.OPEN),
        backend="native",
        initial_capital=InitialCapital(Decimal("100000.00"), "USD"),
        strategies=(
            StrategyEntry(
                id="long_short",
                # Run loads the strategy by import path. Running this file puts its
                # directory on sys.path, so the module is importable by its file name.
                component=f"{DEMO}:LongShortStrategy",
                refit_schedule=RefitSchedule.NEVER,
                params={},
            ),
        ),
        portfolio_construction=ComponentConfig(
            "windtunnel.components.portfolio_construction:EqualSize",
            {"gross_notional": "1000"},
        ),
        risk_manager=ComponentConfig("windtunnel.components.risk_manager:PassThrough", {}),
        # The cost values of the example run config in ADR 0004, Costs (decision 6 on
        # #57). Regulatory fees are 0 on purpose: versioned fee schedules are an open
        # point of ADR 0004, so no current rates are written here.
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


def print_table(name: str, rows: Sequence[object]) -> None:
    print(f"\n{name}")
    if not rows:
        print("  (no rows)")
        return
    header = [field.name for field in dataclasses.fields(rows[0])]  # type: ignore[arg-type]  # result rows are dataclasses
    cells = [[str(getattr(row, column)) for column in header] for row in rows]
    widths = [max(len(text) for text in column) for column in zip(header, *cells, strict=True)]
    for line in [header, *cells]:
        padded = (text.ljust(width) for text, width in zip(line, widths, strict=True))
        print(("  " + "  ".join(padded)).rstrip())


def main() -> None:
    configure_console_logging()
    data_root = resolve_data_root()
    data_root.snapshot_store.mkdir(exist_ok=True)

    request = snapshot_request()
    snapshot_id = find_snapshot(data_root.snapshot_store, request)
    if snapshot_id is None:
        snapshot_id = build_snapshot(data_root.snapshot_store, request)

    # A failed run is not caught: its traceback is printed once and the script exits
    # non-zero.
    completed = run(run_config(snapshot_id), data_root=data_root.path)

    tables = read_run_result(completed.run_dir).tables
    print_table("orders", tables.orders)
    print_table("fills", tables.fills)
    print_table("ledger_cash", tables.ledger_cash)
    print_table("ledger_positions", tables.ledger_positions)
    print_table("cost_lines", tables.cost_lines)
    print(f"\ntotal net PnL: {completed.performance_metrics.total_net_pnl}")
    print(f"run outcome: {completed.outcome}")
    print(f"run directory: {completed.run_dir}")
    for log in sorted(data_root.logs_dir.glob(f"{completed.run_id}-*.log")):
        print(f"run log: {log}")


if __name__ == "__main__":
    main()
