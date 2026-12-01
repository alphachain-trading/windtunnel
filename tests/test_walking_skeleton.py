"""Acceptance tests of the walking skeleton through Run (#53; ADR 0007).

Constant-price and moving-price synthetic snapshots, fill convention (1, open),
EqualSize, PassThrough, the Scripted strategy, zero costs, refit schedule `never`; the
misbehaving test components drive the decision pipeline's guards. All values are
invented.
"""

from __future__ import annotations

import importlib
import re
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tests.cost_configs import ZERO_BORROW, ZERO_COMMISSION, ZERO_SLIPPAGE
from tests.synthetic_paths import constant
from tests.synthetic_snapshots import build_snapshot
from windtunnel.backends.native import NativeBackend
from windtunnel.kernel import (
    ComponentConfig,
    FillConvention,
    FillRow,
    InitialCapital,
    Instrument,
    LedgerCashRow,
    LedgerPositionRow,
    OrderRow,
    OrderStatus,
    PriceField,
    RefitSchedule,
    RunConfig,
    RunConfigError,
    Session,
    StrategyEntry,
)
from windtunnel.persistence import read_run_result
from windtunnel.run import OnExistingRun, RunError, run
from windtunnel.snapshot import Bar

AAA, BBB = Instrument("AAA"), Instrument("BBB")
# Monday to Friday; S0 is history only.
S0, S1, S2, S3, S4 = (Session(date(2026, 3, d)) for d in (2, 3, 4, 5, 6))
SESSIONS = (S0, S1, S2, S3, S4)
P = Decimal("10.000000"), Decimal("20.000000")


def open_intent(intent_id: str, instrument: str, weight: float, strength: float = 1.0) -> Any:
    return {
        "intent_id": intent_id,
        "lifecycle": "open",
        "legs": ({"instrument": instrument, "weight": weight},),
        "strength": strength,
        "strategy_reference": "",
    }


def make_config(snapshot_id: str, schedule: tuple[Any, ...], **changes: Any) -> RunConfig:
    config = RunConfig(
        config_schema_version=1,
        snapshot_id=snapshot_id,
        instruments=(AAA, BBB),
        history_start=S0,
        period_start=S1,
        period_end=S4,
        fill_convention=FillConvention(1, PriceField.OPEN),
        backend="native",
        initial_capital=InitialCapital(Decimal("100000.00"), "USD"),
        strategies=(
            StrategyEntry(
                id="scripted",
                component="tests.components.scripted_strategy:ScriptedStrategy",
                refit_schedule=RefitSchedule.NEVER,
                params={"min_history": 1, "schedule": schedule},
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
    return replace(config, **changes) if changes else config


LONG_AND_SHORT: tuple[Any, ...] = (
    {
        "session": S1,
        "intents": (open_intent("long", "AAA", 1.0), open_intent("short", "BBB", -1.0)),
    },
)


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path / "data"


@pytest.fixture
def snapshot_id(data_root: Path) -> str:
    bars = constant("AAA", SESSIONS, 10.0) + constant("BBB", SESSIONS, 20.0)
    return build_snapshot(data_root / "snapshots", SESSIONS, bars)


# Moving prices, (open, close) per session; open != close and every close differs from
# the previous one, so a fill at the wrong price field, a mark with the previous
# session's close or a sign error in valuation changes the result.
MOVING: dict[str, tuple[tuple[str, str], ...]] = {
    "AAA": (
        ("9.00", "9.50"),  # S0
        ("9.80", "10.00"),  # S1
        ("10.20", "10.50"),  # S2
        ("10.40", "11.00"),  # S3
        ("11.10", "10.80"),  # S4
    ),
    "BBB": (
        ("21.00", "20.50"),  # S0
        ("20.20", "20.00"),  # S1
        ("19.80", "19.50"),  # S2
        ("19.60", "19.00"),  # S3
        ("18.90", "19.20"),  # S4
    ),
}


def moving_bars() -> tuple[Bar, ...]:
    return tuple(
        Bar(
            instrument=Instrument(instrument),
            session=session,
            open=float(o),
            high=max(float(o), float(c)),
            low=min(float(o), float(c)),
            close=float(c),
            volume=1000.0,
        )
        for instrument, path in MOVING.items()
        for session, (o, c) in zip(SESSIONS, path, strict=True)
    )


def visible_entries(directory: Path) -> list[str]:
    if not directory.exists():
        return []
    return sorted(p.name for p in directory.iterdir() if not p.name.startswith("."))


def test_constant_prices_long_and_short_match_the_hand_derived_tables(
    data_root: Path, snapshot_id: str
) -> None:
    completed = run(make_config(snapshot_id, LONG_AND_SHORT), data_root=data_root)

    assert completed.run_dir == data_root / "runs" / completed.run_id
    tables = read_run_result(completed.run_dir).tables
    # EqualSize, N = 1000: AAA 1000 * 1/1 / 10 = 100 long; BBB 1000 * -1/1 / 20 = -50.
    # Decided at close S1, filled at open S2 (1, open); order IDs in instrument order.
    assert tables.orders == (
        OrderRow(1, S1, AAA, 100, S2, PriceField.OPEN, OrderStatus.FILLED, None),
        OrderRow(2, S1, BBB, -50, S2, PriceField.OPEN, OrderStatus.FILLED, None),
    )
    assert tables.fills == (
        FillRow(1, 1, S2, AAA, 100, P[0], P[0]),
        FillRow(2, 2, S2, BBB, -50, P[1], P[1]),
    )
    # Cash: 100000 - 100 * 10 + 50 * 20 = 100000 in every session.
    assert tables.ledger_cash == tuple(
        LedgerCashRow(s, Decimal("100000.00")) for s in (S1, S2, S3, S4)
    )
    assert tables.ledger_positions == tuple(
        row
        for s in (S2, S3, S4)
        for row in (
            LedgerPositionRow(s, AAA, 100, P[0], False),
            LedgerPositionRow(s, BBB, -50, P[1], False),
        )
    )
    # 100000 + (100 * 10 - 50 * 20) - 100000.
    assert completed.performance_metrics.total_net_pnl == Decimal(0)


def test_moving_prices_long_and_short_match_the_hand_derived_tables(data_root: Path) -> None:
    snapshot_id = build_snapshot(data_root / "snapshots", SESSIONS, moving_bars())
    completed = run(make_config(snapshot_id, LONG_AND_SHORT), data_root=data_root)

    tables = read_run_result(completed.run_dir).tables
    # EqualSize, N = 1000, at the close of the decision session S1:
    # AAA 1000 * 1/1 / 10.00 = 100 long; BBB 1000 * -1/1 / 20.00 = -50.
    assert tables.orders == (
        OrderRow(1, S1, AAA, 100, S2, PriceField.OPEN, OrderStatus.FILLED, None),
        OrderRow(2, S1, BBB, -50, S2, PriceField.OPEN, OrderStatus.FILLED, None),
    )
    # (1, open): filled at the open of S2, AAA 10.20 and BBB 19.80, not at a close.
    # Zero costs: the fill price equals the reference price.
    assert tables.fills == (
        FillRow(1, 1, S2, AAA, 100, Decimal("10.200000"), Decimal("10.200000")),
        FillRow(2, 2, S2, BBB, -50, Decimal("19.800000"), Decimal("19.800000")),
    )
    # S1: no fill yet, 100000.00. S2: 100000.00 - 100 * 10.20 + 50 * 19.80
    # = 100000.00 - 1020.00 + 990.00 = 99970.00; no fills after S2.
    assert tables.ledger_cash == (
        LedgerCashRow(S1, Decimal("100000.00")),
        LedgerCashRow(S2, Decimal("99970.00")),
        LedgerCashRow(S3, Decimal("99970.00")),
        LedgerCashRow(S4, Decimal("99970.00")),
    )
    # Positions from S2 on, each marked at that session's own close.
    assert tables.ledger_positions == (
        LedgerPositionRow(S2, AAA, 100, Decimal("10.500000"), False),
        LedgerPositionRow(S2, BBB, -50, Decimal("19.500000"), False),
        LedgerPositionRow(S3, AAA, 100, Decimal("11.000000"), False),
        LedgerPositionRow(S3, BBB, -50, Decimal("19.000000"), False),
        LedgerPositionRow(S4, AAA, 100, Decimal("10.800000"), False),
        LedgerPositionRow(S4, BBB, -50, Decimal("19.200000"), False),
    )
    # Last session S4: 99970.00 + 100 * 10.80 - 50 * 19.20 - 100000.00
    # = 99970.00 + 1080.00 - 960.00 - 100000.00 = 90.00.
    # Per leg: AAA long (10.80 - 10.20) * 100 = 60; BBB short (19.80 - 19.20) * 50 = 30.
    assert completed.performance_metrics.total_net_pnl == Decimal("90.00")


def test_a_run_failing_after_the_first_step_leaves_nothing(
    data_root: Path, snapshot_id: str
) -> None:
    # An intent outside the universe on the period end fails the run after S3.
    schedule = ({"session": S4, "intents": (open_intent("late", "CCC", 1.0),)},)
    with pytest.raises(RuntimeError, match="outside the universe"):
        run(make_config(snapshot_id, schedule), data_root=data_root)
    assert visible_entries(data_root / "runs") == []


def test_the_same_run_id_twice_under_fail_fails_before_the_first_step(
    data_root: Path, snapshot_id: str
) -> None:
    config = make_config(snapshot_id, LONG_AND_SHORT)
    completed = run(config, data_root=data_root)
    with pytest.raises(RunError, match="already exists"):
        run(config, data_root=data_root, on_existing_run=OnExistingRun.FAIL)
    assert visible_entries(data_root / "runs") == [completed.run_id]


@pytest.mark.parametrize(
    ("intents", "message"),
    [
        ((open_intent("x", "CCC", 1.0),), "outside the universe"),
        ((open_intent("x", "AAA", 1.0, strength=0.0),), "strength"),
        ((open_intent("x", "AAA", 0.0),), "all-zero"),
        ((open_intent("x", "AAA", 1.0), open_intent("x", "BBB", 1.0)), "more than one record"),
    ],
    ids=[
        "unknown-instrument",
        "strength",
        "zero-weights",
        "duplicate",
    ],
)
def test_invalid_or_unsupported_intents_fail_the_run(
    data_root: Path, snapshot_id: str, intents: tuple[Any, ...], message: str
) -> None:
    schedule = ({"session": S1, "intents": intents},)
    with pytest.raises(RuntimeError, match=message):
        run(make_config(snapshot_id, schedule), data_root=data_root)
    assert visible_entries(data_root / "runs") == []


def test_reusing_an_intent_id_fails_the_run(data_root: Path, snapshot_id: str) -> None:
    schedule = (
        {"session": S1, "intents": (open_intent("x", "AAA", 1.0),)},
        {"session": S2, "intents": (open_intent("x", "AAA", 1.0),)},
    )
    with pytest.raises(RuntimeError, match="already used"):
        run(make_config(snapshot_id, schedule), data_root=data_root)


def run_leaves_nothing(data_root: Path) -> bool:
    """No run log and no run result under `data_root`."""
    return visible_entries(data_root / "logs") == [] and visible_entries(data_root / "runs") == []


def test_an_unknown_backend_fails_before_the_run_id(data_root: Path, snapshot_id: str) -> None:
    config = make_config(snapshot_id, LONG_AND_SHORT, backend="nautilus")
    with pytest.raises(RunConfigError, match="unknown backend 'nautilus'"):
        run(config, data_root=data_root, log_file=True)
    assert run_leaves_nothing(data_root)


def test_a_fill_convention_the_backend_does_not_declare_fails_before_the_run_id(
    data_root: Path, snapshot_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The native backend declares all three conventions; one declaring fewer stands in.
    only_open = frozenset({FillConvention(1, PriceField.OPEN)})
    monkeypatch.setattr(NativeBackend, "fill_conventions", only_open)
    config = make_config(
        snapshot_id, LONG_AND_SHORT, fill_convention=FillConvention(1, PriceField.CLOSE)
    )
    with pytest.raises(RunConfigError, match="'native' does not support fill convention"):
        run(config, data_root=data_root, log_file=True)
    assert run_leaves_nothing(data_root)


MISBEHAVING = "tests.components.misbehaving"
EQUAL_SIZE = ComponentConfig(
    "windtunnel.components.portfolio_construction:EqualSize",
    {"gross_notional": "1000"},
)
PASS_THROUGH = ComponentConfig("windtunnel.components.risk_manager:PassThrough", {})


def two_leg_intent(intent_id: str) -> Any:
    return {
        "intent_id": intent_id,
        "lifecycle": "open",
        "legs": (
            {"instrument": "AAA", "weight": 1.0},
            {"instrument": "BBB", "weight": -1.0},
        ),
        "strength": 1.0,
        "strategy_reference": "",
    }


PAIR: tuple[Any, ...] = ({"session": S1, "intents": (two_leg_intent("pair"),)},)


@pytest.mark.parametrize(
    ("fault", "message"),
    [
        ("wrong_keys", "Portfolio construction returned keys"),
        ("missing_leg", "does not cover exactly its legs"),
        ("extra_leg", "does not cover exactly its legs"),
        ("zero_target", "whose weights are nonzero; Portfolio construction must reject"),
    ],
)
def test_a_misbehaving_portfolio_construction_fails_the_run(
    data_root: Path, snapshot_id: str, fault: str, message: str
) -> None:
    portfolio_construction = ComponentConfig(
        f"{MISBEHAVING}:MisbehavingPortfolioConstruction", {"fault": fault}
    )
    config = make_config(
        snapshot_id,
        PAIR,
        portfolio_construction=portfolio_construction,
        risk_manager=PASS_THROUGH,
    )
    with pytest.raises(RuntimeError, match=message):
        run(config, data_root=data_root)
    assert visible_entries(data_root / "runs") == []


@pytest.mark.parametrize(
    ("fault", "message"),
    [
        ("wrong_keys", "Risk manager returned fates"),
    ],
)
def test_a_misbehaving_risk_manager_fails_the_run(
    data_root: Path, snapshot_id: str, fault: str, message: str
) -> None:
    risk_manager = ComponentConfig(f"{MISBEHAVING}:MisbehavingRiskManager", {"fault": fault})
    config = make_config(
        snapshot_id,
        PAIR,
        portfolio_construction=EQUAL_SIZE,
        risk_manager=risk_manager,
    )
    with pytest.raises(RuntimeError, match=message):
        run(config, data_root=data_root)
    assert visible_entries(data_root / "runs") == []


# Built-in components: slot, internal module, class (ADR 0004, component naming; #90).
BUILT_INS = (
    ("portfolio_construction", "equal_size", "EqualSize"),
    ("risk_manager", "pass_through", "PassThrough"),
    ("commission", "ibkr_fixed", "IbkrFixed"),
    ("borrow", "flat_borrow", "FlatBorrow"),
    ("slippage", "fixed_bps", "FixedBpsSlippage"),
)
# Every built-in, including the strategies, which have no component slot in a run config.
EXPORTED = (
    *BUILT_INS,
    ("strategy", "pairs_trading", "PairsTrading"),
    ("strategy", "residual_pairs_trading", "ResidualPairsTrading"),
)


@pytest.mark.parametrize(("kind", "module", "name"), BUILT_INS)
def test_a_built_in_component_named_by_its_internal_path_fails_before_the_run_id(
    data_root: Path, snapshot_id: str, kind: str, module: str, name: str
) -> None:
    internal = f"windtunnel.components.{kind}.{module}:{name}"
    config = make_config(snapshot_id, LONG_AND_SHORT, **{kind: ComponentConfig(internal, {})})
    message = (
        f"component '{internal}' is an internal path; "
        f"use the public path 'windtunnel.components.{kind}:{name}'"
    )
    with pytest.raises(RunConfigError, match=f"^{re.escape(message)}$"):
        run(config, data_root=data_root, log_file=True)
    assert run_leaves_nothing(data_root)


def test_a_strategy_named_by_an_internal_path_fails_before_the_run_id(
    data_root: Path, snapshot_id: str
) -> None:
    base = make_config(snapshot_id, LONG_AND_SHORT)
    entry = replace(
        base.strategies[0], component="windtunnel.components.strategy.pairs_trading:PairsTrading"
    )
    config = replace(base, strategies=(entry,))
    with pytest.raises(
        RunConfigError,
        match=re.escape(
            "component 'windtunnel.components.strategy.pairs_trading:PairsTrading' is an "
            "internal path; use the public path 'windtunnel.components.strategy:PairsTrading'"
        ),
    ):
        run(config, data_root=data_root, log_file=True)
    assert run_leaves_nothing(data_root)


@pytest.mark.parametrize(("kind", "module", "name"), EXPORTED)
def test_a_built_in_component_is_exported_from_its_kind_package(
    kind: str, module: str, name: str
) -> None:
    exported = getattr(importlib.import_module(f"windtunnel.components.{kind}"), name)
    internal = getattr(importlib.import_module(f"windtunnel.components.{kind}.{module}"), name)
    assert exported is internal


def test_built_in_components_run_by_their_public_paths(data_root: Path, snapshot_id: str) -> None:
    config = make_config(snapshot_id, LONG_AND_SHORT)
    for kind, _, name in BUILT_INS:
        assert getattr(config, kind).component == f"windtunnel.components.{kind}:{name}"
    run(config, data_root=data_root, log_file=True)
    # Positive control of `run_leaves_nothing`, the assertion of the rejection tests.
    assert not run_leaves_nothing(data_root)


def test_a_component_outside_windtunnel_components_runs_unchanged(
    data_root: Path, snapshot_id: str
) -> None:
    # The strategy of `make_config` lives in tests/components, outside the checked prefix.
    config = make_config(snapshot_id, LONG_AND_SHORT)
    assert config.strategies[0].component.startswith("tests.components.")
    run(config, data_root=data_root, log_file=True)
    assert not run_leaves_nothing(data_root)
