"""Calls of `refit` through Run (#56; ADR 0001, Refit schedule; ADR 0005).

The snapshot's calendar runs from Monday 2026-03-02 to Tuesday 2026-03-24, weekdays;
the run's period is Monday 2026-03-09 to Friday 2026-03-13, with history from 03-02.
The Scripted strategy checks the refit sessions it expects. All values are invented.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tests.synthetic_paths import constant
from tests.synthetic_snapshots import build_snapshot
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
from windtunnel.run import RunError, run

AAA = Instrument("AAA")
FIRST = Session(date(2026, 3, 2))
CALENDAR = tuple(
    Session(d) for d in (FIRST + timedelta(days=n) for n in range(23)) if d.weekday() < 5
)
HISTORY_START, PERIOD_START, PERIOD_END = (Session(date(2026, 3, d)) for d in (2, 9, 13))
SCRIPTED = "tests.components.scripted_strategy:ScriptedStrategy"
MISBEHAVING = "tests.components.misbehaving_strategy"


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path / "data"


@pytest.fixture
def snapshot_id(data_root: Path) -> str:
    return build_snapshot(data_root / "snapshots", CALENDAR, constant("AAA", CALENDAR, 10.0))


def make_config(
    snapshot_id: str,
    schedule: RefitSchedule,
    component: str = SCRIPTED,
    params: dict[str, Any] | None = None,
) -> RunConfig:
    return RunConfig(
        config_schema_version=1,
        snapshot_id=snapshot_id,
        instruments=(AAA,),
        history_start=HISTORY_START,
        period_start=PERIOD_START,
        period_end=PERIOD_END,
        fill_convention=FillConvention(1, PriceField.OPEN),
        backend="native",
        initial_capital=InitialCapital(Decimal("100000.00"), "USD"),
        strategies=(
            StrategyEntry(
                id="s",
                component=component,
                refit_schedule=schedule,
                params={"min_history": 1, "schedule": ()} if params is None else params,
            ),
        ),
        portfolio_construction=ComponentConfig(
            "windtunnel.components.portfolio_construction.equal_size:EqualSize",
            {"gross_notional": "1000"},
        ),
        risk_manager=ComponentConfig(
            "windtunnel.components.risk_manager.pass_through:PassThrough", {}
        ),
    )


def test_a_strategy_without_refit_fails_even_under_never(data_root: Path, snapshot_id: str) -> None:
    config = make_config(snapshot_id, RefitSchedule.NEVER, f"{MISBEHAVING}:WithoutRefit", {})
    with pytest.raises(RunError, match=r"lacks \['refit'\]"):
        run(config, data_root=data_root, log_file=False)
    assert not (data_root / "runs").exists() or not any((data_root / "runs").iterdir())
