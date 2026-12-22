"""Known answer: `PairsTrading` recovers the hedge ratio of a synthetic pair with each of the
four estimators of the `hedge` group, through Run (#413; ADR 0007).

The pair is (A, B) of `tests.synthetic_hedge` on seed 0, one design per estimator; A is the
reference leg. The `fit` record of every refit holds the hedge ratio. It is within the
design's tolerance of β (derived in `test_hedge_fit`, at these refit sessions) and equals the
feature function on the log closes of its window, so the strategy passes `kind`, `fit_on` and
the hedge window through: `lookback` levels, or `lookback` returns over `lookback` + 1 sessions.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any, Final

import numpy as np
import pytest

from tests.cost_configs import ZERO_BORROW, ZERO_COMMISSION, ZERO_SLIPPAGE
from tests.synthetic_hedge import DESIGNS, HEDGE_RATIO, Design, design_bars, design_levels
from tests.synthetic_snapshots import build_snapshot
from tests.test_hedge_fit import (
    COUNT,
    LOOKBACK,
    PERIOD_START,
    SESSIONS,
    TOLERANCE,
    refit_rows,
    window_sessions,
)
from windtunnel.components.strategy.features import fit_hedge
from windtunnel.kernel import (
    ComponentConfig,
    FillConvention,
    InitialCapital,
    Instrument,
    PriceField,
    RefitSchedule,
    RunConfig,
    StrategyEntry,
)
from windtunnel.persistence import read_trace
from windtunnel.run import run

A: Final = Instrument("n4")
B: Final = Instrument("c9")


def fit_records(data_root: Path, design: Design) -> tuple[dict[str, Any], ...]:
    """The `fit` records of the one run of `design`."""
    levels = design_levels(design, COUNT, seed=0)
    snapshot_id = build_snapshot(
        data_root / "snapshots", SESSIONS, design_bars(SESSIONS, A, B, levels)
    )
    kind, fit_on = design
    run_config = RunConfig(
        config_schema_version=1,
        snapshot_id=snapshot_id,
        instruments=(A, B),
        history_start=SESSIONS[0],
        period_start=SESSIONS[PERIOD_START],
        period_end=SESSIONS[-1],
        fill_convention=FillConvention(1, PriceField.OPEN),
        backend="native",
        initial_capital=InitialCapital(Decimal("100000.00"), "USD"),
        strategies=(
            StrategyEntry(
                id="pairs",
                component="windtunnel.components.strategy:PairsTrading",
                refit_schedule=RefitSchedule.LAST_SESSION_OF_MONTH,
                params={
                    "pair": (A, B),
                    "hedge": {
                        "kind": kind.value,
                        "fit_on": fit_on.value,
                        "lookback": LOOKBACK,
                        "min_observations": LOOKBACK,
                    },
                    "z_score": {"kind": "frozen"},
                    "entry_conditions": ({"kind": "z_threshold", "entry_z": "1.0"},),
                    "exit_z": "0.0",
                    "exits": (),
                },
            ),
        ),
        portfolio_construction=ComponentConfig(
            "windtunnel.components.portfolio_construction:EqualSize",
            {"gross_notional": "10000"},
        ),
        risk_manager=ComponentConfig("windtunnel.components.risk_manager:PassThrough", {}),
        commission=ZERO_COMMISSION,
        borrow=ZERO_BORROW,
        slippage=ZERO_SLIPPAGE,
    )
    run_dir = run(run_config, data_root=data_root, trace=frozenset({"fit"})).run_dir
    return read_trace(run_dir, "pairs", "fit").rows


@pytest.mark.parametrize("design", DESIGNS, ids=lambda d: f"{d[0]}-{d[1]}")
def test_every_refit_recovers_the_hedge_ratio_of_the_design(design: Design, tmp_path: Path) -> None:
    records = fit_records(tmp_path / "data", design)
    rows = refit_rows()
    assert [r["session"] for r in records] == [SESSIONS[row] for row in rows]
    assert all(r["valid"] for r in records)
    errors = [abs(r["hedge_ratio"] - HEDGE_RATIO) for r in records]
    assert max(errors) <= TOLERANCE[design]
    # The log closes the strategy reads are those of the bars.
    logs = np.log(np.exp(design_levels(design, COUNT, seed=0)))
    kind, fit_on = design
    span = window_sessions(fit_on)
    for record, end in zip(records, rows, strict=True):
        window = logs[end + 1 - span : end + 1]
        fit = fit_hedge(window, np.ones(span, dtype=np.bool_), kind, fit_on, LOOKBACK)
        assert fit is not None
        assert record["hedge_ratio"] == pytest.approx(fit.hedge_ratio, rel=1e-12)
        assert record["mean"] == pytest.approx(fit.mean, rel=1e-12)
        assert record["standard_deviation"] == pytest.approx(fit.standard_deviation, rel=1e-12)
