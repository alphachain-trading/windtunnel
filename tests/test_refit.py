"""Calls of `refit` through Run (#56; ADR 0001, Refit schedule; ADR 0005).

The snapshot's calendar runs from Monday 2026-03-02 to Tuesday 2026-03-24, weekdays;
the run's period is Monday 2026-03-09 to Friday 2026-03-13, with history from 03-02.
Unless the refit schedule is `never`, the Engine also calls the refit at the first session
of the period (D1 on #96). `RefitCheckingStrategy` checks the refit sessions it expects.
All values are invented.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from tests.components.scripted_strategy import ScriptedExpectationError
from tests.cost_configs import ZERO_BORROW, ZERO_COMMISSION, ZERO_SLIPPAGE
from tests.synthetic_paths import constant
from tests.synthetic_snapshots import build_snapshot
from windtunnel.decision_pipeline import DecisionPipeline, DecisionPipelineError
from windtunnel.kernel import (
    ComponentConfig,
    FillConvention,
    InitialCapital,
    Instrument,
    PriceField,
    RefitSchedule,
    RunConfig,
    RunConfigError,
    Session,
    StrategyEntry,
)
from windtunnel.run import run
from windtunnel.strategy_interface import BarField, DataView, DividendEvent, SplitEvent

AAA = Instrument("AAA")
FIRST = Session(date(2026, 3, 2))
CALENDAR = tuple(
    Session(d) for d in (FIRST + timedelta(days=n) for n in range(23)) if d.weekday() < 5
)
HISTORY_START, PERIOD_START, PERIOD_END = (Session(date(2026, 3, d)) for d in (2, 9, 13))
REFIT_CHECKING = "tests.components.scripted_strategy:RefitCheckingStrategy"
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
    component: str = REFIT_CHECKING,
    params: dict[str, Any] | None = None,
    period_start: Session = PERIOD_START,
) -> RunConfig:
    return RunConfig(
        config_schema_version=1,
        snapshot_id=snapshot_id,
        instruments=(AAA,),
        history_start=HISTORY_START,
        period_start=period_start,
        period_end=PERIOD_END,
        fill_convention=FillConvention(1, PriceField.OPEN),
        backend="native",
        initial_capital=InitialCapital(Decimal("100000.00"), "USD"),
        strategies=(
            StrategyEntry(
                id="s",
                component=component,
                refit_schedule=schedule,
                params=scripted(()) if params is None else params,
            ),
        ),
        portfolio_construction=ComponentConfig(
            "windtunnel.components.portfolio_construction:EqualSize",
            {"gross_notional": "1000"},
        ),
        risk_manager=ComponentConfig("windtunnel.components.risk_manager:PassThrough", {}),
        commission=ZERO_COMMISSION,
        borrow=ZERO_BORROW,
        slippage=ZERO_SLIPPAGE,
    )


def test_a_strategy_without_refit_fails_even_under_never(data_root: Path, snapshot_id: str) -> None:
    # An invalid run config: checked on the class, before the run ID (decision 1 on the
    # implementation plan of #62).
    config = make_config(snapshot_id, RefitSchedule.NEVER, f"{MISBEHAVING}:WithoutRefit", {})
    with pytest.raises(RunConfigError, match=r"lacks \['refit'\]"):
        run(config, data_root=data_root)
    assert not (data_root / "logs").exists() or not any((data_root / "logs").iterdir())
    assert not (data_root / "runs").exists() or not any((data_root / "runs").iterdir())


def d(day: int) -> Session:
    return Session(date(2026, 3, day))


def scripted(expected: tuple[Session, ...]) -> dict[str, Any]:
    return {"min_history": 1, "schedule": (), "expected_refit_sessions": expected}


def no_run_result(data_root: Path) -> bool:
    runs = data_root / "runs"
    return not runs.exists() or not any(runs.iterdir())


@pytest.mark.parametrize(
    ("schedule", "period_start", "expected"),
    [
        # The weekly refit sessions of the snapshot's calendar are 03-06, 03-13 and 03-20.
        # 03-06 lies before period_start and 03-20 after period_end, so neither is called;
        # period_end 03-13 is, and it is a refit session only because the snapshot's
        # calendar continues with 03-16 (decision 1 on #56). period_start 03-09 is the
        # refit at the first session of the period.
        pytest.param(
            RefitSchedule.LAST_SESSION_OF_ISO_WEEK, d(9), (d(9), d(13)), id="period-filter"
        ),
        # The calendar ends inside March, so it has no monthly refit session; only the
        # refit at the first session of the period is called.
        pytest.param(RefitSchedule.LAST_SESSION_OF_MONTH, d(9), (d(9),), id="month"),
        # period_start 03-06 is itself a weekly refit session: one refit there.
        pytest.param(
            RefitSchedule.LAST_SESSION_OF_ISO_WEEK,
            d(6),
            (d(6), d(13)),
            id="first-session-is-a-refit-session",
        ),
        pytest.param(
            RefitSchedule.EVERY_SESSION,
            d(9),
            (d(9), d(10), d(11), d(12), d(13)),
            id="every-session",
        ),
        pytest.param(RefitSchedule.NEVER, d(9), (), id="never"),
    ],
)
def test_refit_is_called_on_exactly_the_refit_sessions_of_the_period(
    data_root: Path,
    snapshot_id: str,
    schedule: RefitSchedule,
    period_start: Session,
    expected: tuple[Session, ...],
) -> None:
    # The Scripted strategy fails the run on an unexpected, a missed or a second refit on
    # a session, on a refit after its session's decide and on a data view not ending at
    # the refit session.
    config = make_config(
        snapshot_id, schedule, params=scripted(expected), period_start=period_start
    )
    run(config, data_root=data_root)


@dataclass(frozen=True)
class _OneSessionEarly:
    """`view` without its last session: what the previous session's data view shows."""

    view: DataView

    @property
    def sessions(self) -> tuple[Session, ...]:
        return self.view.sessions[:-1]

    @property
    def instruments(self) -> tuple[Instrument, ...]:
        return self.view.instruments

    def bars(
        self,
        field: BarField,
        instruments: Sequence[Instrument] | None = None,
        lookback: int | None = None,
    ) -> NDArray[np.float64]:
        rows = self.view.bars(field, instruments)[:-1]
        return rows if lookback is None else rows[len(rows) - lookback :]

    # The scripted strategy reads only `sessions`; events and attributes pass through.
    def dividends(self) -> tuple[DividendEvent, ...]:
        return self.view.dividends()

    def splits(self) -> tuple[SplitEvent, ...]:
        return self.view.splits()

    def instrument_attributes(self) -> Mapping[Instrument, Mapping[str, str]]:
        return self.view.instrument_attributes()


def test_a_refit_with_the_previous_sessions_data_view_fails(
    data_root: Path, snapshot_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Stands in for a session loop that refits with the wrong data view: the view is cut
    # one session early, as the previous session's view would be. The first refit is the
    # one at the first session of the period, 03-09, whose previous session is 03-06.
    original = DecisionPipeline.refit

    def refit_with_previous_view(self: DecisionPipeline, session: Session, view: DataView) -> None:
        original(self, session, _OneSessionEarly(view))

    monkeypatch.setattr(DecisionPipeline, "refit", refit_with_previous_view)
    config = make_config(
        snapshot_id, RefitSchedule.LAST_SESSION_OF_ISO_WEEK, params=scripted((d(9), d(13)))
    )
    message = "refit on 2026-03-09 got a data view ending at 2026-03-06, expected 2026-03-09"
    with pytest.raises(ScriptedExpectationError, match=message):
        run(config, data_root=data_root)
    assert no_run_result(data_root)


def test_a_second_refit_on_the_same_session_fails(
    data_root: Path, snapshot_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Positive control of the check behind "refit runs once": stands in for a session
    # loop that calls the refit twice on a session. Under every_session, so the message
    # does not depend on the refit at the first session of the period.
    original = DecisionPipeline.refit

    def refit_twice(self: DecisionPipeline, session: Session, view: DataView) -> None:
        original(self, session, view)
        original(self, session, view)

    monkeypatch.setattr(DecisionPipeline, "refit", refit_twice)
    config = make_config(
        snapshot_id,
        RefitSchedule.EVERY_SESSION,
        params=scripted((d(9), d(10), d(11), d(12), d(13))),
    )
    message = (
        r"second refit on 2026-03-09: expected refit sessions "
        r"\['2026-03-09', '2026-03-10', '2026-03-11', '2026-03-12', '2026-03-13'\], "
        r"actual \['2026-03-09', '2026-03-09'\]$"
    )
    with pytest.raises(ScriptedExpectationError, match=message):
        run(config, data_root=data_root)
    assert no_run_result(data_root)


@pytest.mark.parametrize(
    ("schedule", "expected", "message"),
    [
        pytest.param(
            RefitSchedule.EVERY_SESSION,
            (d(9), d(10), d(12), d(13)),
            r"unexpected refit on 2026-03-11: expected refit sessions "
            r"\['2026-03-09', '2026-03-10', '2026-03-12', '2026-03-13'\], "
            r"actual \['2026-03-09', '2026-03-10', '2026-03-11'\]",
            id="unexpected",
        ),
        pytest.param(
            RefitSchedule.NEVER,
            (d(13),),
            r"no refit on \['2026-03-13'\] before decide on 2026-03-13: "
            r"expected refit sessions \['2026-03-13'\], actual \[\]",
            id="missed",
        ),
    ],
)
def test_a_refit_mismatch_fails_the_run_with_expected_and_actual(
    data_root: Path,
    snapshot_id: str,
    schedule: RefitSchedule,
    expected: tuple[Session, ...],
    message: str,
) -> None:
    config = make_config(snapshot_id, schedule, params=scripted(expected))
    with pytest.raises(ScriptedExpectationError, match=message):
        run(config, data_root=data_root)
    assert no_run_result(data_root)


def test_a_refit_that_returns_a_value_fails_the_run(data_root: Path, snapshot_id: str) -> None:
    config = make_config(
        snapshot_id, RefitSchedule.EVERY_SESSION, f"{MISBEHAVING}:RefitReturnsIntents", {}
    )
    with pytest.raises(DecisionPipelineError, match="refit must return None"):
        run(config, data_root=data_root)
    assert no_run_result(data_root)
