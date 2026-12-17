"""The cost estimate of the decision context through Run (#297; ADR 0005; glossary: Cost
estimate).

EqualSize (N = 1000) on constant closes AAA 10.00 and BBB 20.00; legs AAA +1, BBB -1,
holding 10 calendar days. Every expected value is derived by hand below.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from tests.components import estimate_strategy
from tests.cost_configs import borrow, commission, slippage
from tests.synthetic_paths import constant
from tests.synthetic_snapshots import build_snapshot
from tests.test_walking_skeleton import SESSIONS, make_config
from windtunnel.kernel import ComponentConfig, Instrument
from windtunnel.persistence import read_run_result
from windtunnel.run import run
from windtunnel.strategy_interface import RejectedUnsizable, RoundTripEstimate


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path / "data"


@pytest.fixture
def snapshot_id(data_root: Path) -> str:
    bars = constant("AAA", SESSIONS, 10.0) + constant("BBB", SESSIONS, 20.0)
    return build_snapshot(data_root / "snapshots", SESSIONS, bars)


def estimate_run(
    data_root: Path,
    snapshot_id: str,
    gross_notional: str,
    strategy: str = "EstimateStrategy",
) -> Path:
    estimate_strategy.ANSWERS.clear()
    config = make_config(
        snapshot_id,
        (),
        commission=commission(
            per_share="0.005", min_per_order="1.00", max_pct_of_trade_value="0.01"
        ),
        slippage=slippage("2"),
        borrow=borrow("0.032"),
        portfolio_construction=ComponentConfig(
            "windtunnel.components.portfolio_construction:EqualSize",
            {"gross_notional": gross_notional},
        ),
    )
    entry = replace(
        config.strategies[0], component=f"tests.components.estimate_strategy:{strategy}"
    )
    completed = run(replace(config, strategies=(entry,)), data_root=data_root)
    return completed.run_dir


def test_the_estimate_is_the_round_trip_of_the_runs_own_components(
    data_root: Path, snapshot_id: str
) -> None:
    run_dir = estimate_run(data_root, snapshot_id, "1000")

    # Sizing: AAA 1000 * 0.5 / 10 = 50 long; BBB 1000 * -0.5 / 20 = -25 short; gross
    # 50 * 10 + 25 * 20 = 1000.
    # Fill prices at 2 bps: AAA +50 @ 10.002 and -50 @ 9.998; BBB -25 @ 19.996 and +25 @ 20.004.
    # Commission: every fill pays the 1.00 minimum (the 1 % cap is 5.00 or 4.99): 4.00.
    # Slippage: 50 * 0.002 * 2 + 25 * 0.004 * 2 = 0.20 + 0.20 = 0.40 (not rounded).
    # Borrow: 25 * 20 * 0.032 * 10 / 360 = 0.4444, rounded to 0.44.
    expected = RoundTripEstimate(cost=Decimal("4.84"), gross_notional=Decimal("1000"))
    answers = estimate_strategy.ANSWERS
    assert answers
    assert all(answer == expected for _, answer in answers)
    # The estimate books nothing: no orders, fills or audit rows.
    tables = read_run_result(run_dir).tables
    assert tables.orders == ()
    assert tables.fills == ()
    assert tables.audit_records == ()


def test_an_unsizable_estimate_returns_the_portfolio_constructions_reason(
    data_root: Path, snapshot_id: str
) -> None:
    estimate_run(data_root, snapshot_id, "1")

    # N = 1: AAA 1 * 0.5 / 10 = 0.05 shares rounds to zero.
    assert estimate_strategy.ANSWERS
    assert all(
        answer == RejectedUnsizable("AAA rounds to zero shares")
        for _, answer in estimate_strategy.ANSWERS
    )


def test_legs_without_a_close_are_unsizable_with_the_reason_of_the_first_such_leg(
    data_root: Path,
) -> None:
    # OneShare sizes without prices, so Portfolio construction returns a target for BBB, which
    # has a bar on the first session only: its close at the decision is missing (D10 on #297).
    bars = constant("AAA", SESSIONS, 10.0) + constant("BBB", SESSIONS[:1], 20.0)
    snapshot_id = build_snapshot(data_root / "snapshots", SESSIONS, bars)
    estimate_strategy.ANSWERS.clear()
    config = make_config(
        snapshot_id,
        (),
        portfolio_construction=ComponentConfig("tests.components.one_share:OneShare", {}),
    )
    entry = replace(
        config.strategies[0], component="tests.components.estimate_strategy:EstimateStrategy"
    )
    run(replace(config, strategies=(entry,)), data_root=data_root)

    assert estimate_strategy.ANSWERS
    assert all(
        answer == RejectedUnsizable("no close for BBB at decision time")
        for _, answer in estimate_strategy.ANSWERS
    )


def test_a_leg_with_a_zero_target_books_no_fill_and_costs_nothing(
    data_root: Path, snapshot_id: str
) -> None:
    run_dir = estimate_run(data_root, snapshot_id, "1000", "ZeroWeightEstimateStrategy")

    # BBB has weight 0 and a zero target (a correct Portfolio construction allows it); AAA
    # 1000 * 1 / 1 / 10 = 100 long. Fills: +100 @ 10.002 and -100 @ 9.998, each at the 1.00
    # brokerage minimum (the 1 % cap is 10.00): commission 2.00; slippage 100 * 0.002 * 2 =
    # 0.40; no short leg, so no borrow. Total 2.40; gross 1000.
    expected = RoundTripEstimate(cost=Decimal("2.40"), gross_notional=Decimal("1000"))
    assert estimate_strategy.ANSWERS
    assert all(answer == expected for _, answer in estimate_strategy.ANSWERS)
    assert read_run_result(run_dir).tables.fills == ()


def test_the_estimate_prices_at_the_decision_close_through_price_from_float(
    data_root: Path,
) -> None:
    bars = constant("AAA", SESSIONS, 10.1234567) + constant("BBB", SESSIONS, 20.0)
    snapshot_id = build_snapshot(data_root / "snapshots", SESSIONS, bars)
    estimate_run(data_root, snapshot_id, "1000")

    # The price of AAA is 10.123457 (half-even to 6 places). AAA 500 / 10.123457 = 49.39 -> 49;
    # BBB -500 / 20 = -25; gross 49 * 10.123457 + 25 * 20 = 996.049393.
    assert estimate_strategy.ANSWERS
    for _, answer in estimate_strategy.ANSWERS:
        assert isinstance(answer, RoundTripEstimate)
        assert answer.gross_notional == Decimal("996.049393")


def test_several_legs_without_a_close_are_unsizable_with_the_first_such_leg_in_leg_order(
    data_root: Path,
) -> None:
    # No close after the first session. OneShare sizes without prices; the legs are BBB, AAA,
    # CCC (neither ascending nor descending), so the first leg without a close is BBB.
    bars = (
        constant("AAA", SESSIONS[:1], 10.0)
        + constant("BBB", SESSIONS[:1], 20.0)
        + constant("CCC", SESSIONS[:1], 25.0)
    )
    snapshot_id = build_snapshot(data_root / "snapshots", SESSIONS, bars)
    estimate_strategy.ANSWERS.clear()
    config = make_config(
        snapshot_id,
        (),
        portfolio_construction=ComponentConfig("tests.components.one_share:OneShare", {}),
    )
    entry = replace(
        config.strategies[0],
        component="tests.components.estimate_strategy:UnsortedEstimateStrategy",
    )
    universe = (Instrument("AAA"), Instrument("BBB"), Instrument("CCC"))
    run(replace(config, instruments=universe, strategies=(entry,)), data_root=data_root)

    assert estimate_strategy.ANSWERS
    assert all(
        answer == RejectedUnsizable("no close for BBB at decision time")
        for _, answer in estimate_strategy.ANSWERS
    )


@pytest.mark.parametrize(
    "portfolio_construction",
    [
        pytest.param(
            ComponentConfig(
                "windtunnel.components.portfolio_construction:EqualSize",
                {"gross_notional": "1000"},
            ),
            id="equal-size",
        ),
        pytest.param(ComponentConfig("tests.components.one_share:OneShare", {}), id="one-share"),
    ],
)
def test_a_leg_outside_the_universe_fails_the_run(
    data_root: Path, snapshot_id: str, portfolio_construction: ComponentConfig
) -> None:
    # Not a silent "no close" rejection: the data view refuses an instrument outside the
    # universe, in EqualSize's own price lookup and in the cost estimate's.
    estimate_strategy.ANSWERS.clear()
    config = make_config(snapshot_id, (), portfolio_construction=portfolio_construction)
    entry = replace(
        config.strategies[0],
        component="tests.components.estimate_strategy:OutsideUniverseEstimateStrategy",
    )
    with pytest.raises(KeyError, match="instruments not in the universe"):
        run(replace(config, strategies=(entry,)), data_root=data_root)
