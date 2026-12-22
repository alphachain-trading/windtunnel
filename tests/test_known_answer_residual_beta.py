"""Known answer: `ResidualPairsTrading` recovers the hedge ratio of a residual spread with a
known factor structure, through Run (#196; ADR 0007).

The pair is (A, B) of `tests.synthetic_factor_pair` on seed 0, the factors its market and
sector series; A is the reference leg, so an `open` weights the legs (+1, -β) for a long
spread and (-1, +β) for a short one.

The tolerance of 0.20 on β comes from the Monte Carlo script in the PR of #196, over seeds
0-9999 of the generator at this run's refit sessions: the correct estimator's largest
error is 0.19921, and on every seed each faulty estimator misses β by more at some refit,
by at least 0.20320. The faulty estimators are levels from the total-return index without a
factor model, the market factor only, the sector factor only and leg regressions without
a constant.

The time stop (D4 on #196) keeps the run trading: without it, an intent whose z-score under
its frozen fitted state never reaches `exit_z` stays open to the end of the period.
MIN_OPENS follows #163; the seed-0 run has 42 `open`s, 21 long and 21 short.

A sorts after B, so a strategy that sorts the IDs trades the inverse pair.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Final

import pytest

from tests.cost_configs import ZERO_BORROW, ZERO_COMMISSION, ZERO_SLIPPAGE
from tests.synthetic_factor_pair import HEDGE_RATIO, synthetic_factor_pair_bars
from tests.synthetic_pair import weekdays
from tests.synthetic_snapshots import build_snapshot
from windtunnel.kernel import (
    ComponentConfig,
    FillConvention,
    InitialCapital,
    Instrument,
    Lifecycle,
    PriceField,
    RefitSchedule,
    RunConfig,
    StrategyEntry,
)
from windtunnel.persistence import read_run_result
from windtunnel.run import run

A: Final = Instrument("n4")
B: Final = Instrument("c9")
MARKET: Final = Instrument("m7")
SECTOR: Final = Instrument("s2")
TOLERANCE: Final = 0.20
MIN_OPENS: Final = 20

# The weights of one `open`: (first leg A, second leg B).
type Weights = tuple[float, float]


@pytest.fixture(scope="module")
def open_weights(tmp_path_factory: pytest.TempPathFactory) -> list[Weights]:
    """The leg weights of every `open` of the one run."""
    data_root = tmp_path_factory.mktemp("known_answer_residual") / "data"
    sessions = weekdays(date(2020, 1, 6), 750)
    bars = synthetic_factor_pair_bars(sessions, A, B, MARKET, SECTOR, seed=0)
    snapshot_id = build_snapshot(data_root / "snapshots", sessions, bars)
    run_config = RunConfig(
        config_schema_version=1,
        snapshot_id=snapshot_id,
        instruments=(A, B, MARKET, SECTOR),
        history_start=sessions[0],
        period_start=sessions[250],
        period_end=sessions[749],
        fill_convention=FillConvention(1, PriceField.OPEN),
        backend="native",
        initial_capital=InitialCapital(Decimal("100000.00"), "USD"),
        strategies=(
            StrategyEntry(
                id="pairs",
                component="windtunnel.components.strategy:ResidualPairsTrading",
                refit_schedule=RefitSchedule.LAST_SESSION_OF_ISO_WEEK,
                params={
                    "pair_selection": {"kind": "fixed", "pair": (A, B)},
                    "factor_model": {
                        "kind": "wls",
                        "factors": (MARKET, SECTOR),
                        "return_type": "log",
                        "lookback": 250,
                        "min_observations": 250,
                        "half_life": 126,
                    },
                    "sectors": (),
                    "eligibility_windows": {"first_sessions": {}, "last_sessions": {}},
                    "hedge": {
                        "kind": "ols",
                        "fit_on": "levels",
                        "lookback": 251,
                        "min_observations": 251,
                    },
                    "z_score": {"kind": "frozen"},
                    "entry_conditions": ({"kind": "z_threshold", "entry_z": "1.0"},),
                    "exit_z": "0.0",
                    "exits": ({"kind": "time_stop", "sessions": 10, "cooldown": "none"},),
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
    tables = read_run_result(run(run_config, data_root=data_root).run_dir).tables
    legs = {(leg.intent_id, leg.session, leg.instrument): leg.weight for leg in tables.audit_legs}
    weights: list[Weights] = []
    for record in tables.audit_records:
        if record.lifecycle == Lifecycle.OPEN:
            first = legs[record.intent_id, record.session, A]
            second = legs[record.intent_id, record.session, B]
            assert first is not None and second is not None
            weights.append((first, second))
    return weights


def test_every_open_weights_the_second_leg_by_the_hedge_ratio(
    open_weights: list[Weights],
) -> None:
    # The first leg's weight gives the direction: +1 long (second leg -β), -1 short (+β).
    assert {first for first, _ in open_weights} <= {1.0, -1.0}
    wrong = [
        (first, second)
        for first, second in open_weights
        if second != pytest.approx(-first * HEDGE_RATIO, abs=TOLERANCE)
    ]
    assert wrong == []


def test_the_run_opens_often_enough_and_in_both_directions(open_weights: list[Weights]) -> None:
    # Otherwise the assertion on β passes vacuously, overall or for one direction.
    assert len(open_weights) >= MIN_OPENS
    assert {first for first, _ in open_weights} == {1.0, -1.0}
