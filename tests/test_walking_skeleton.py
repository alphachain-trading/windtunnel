"""Acceptance tests of the walking skeleton through Run (#53; ADR 0007).

Constant-price synthetic snapshot, fill convention (1, open), EqualSize, PassThrough,
the Scripted strategy, zero costs, refit schedule `never`. All values are invented.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tests.synthetic_paths import constant
from tests.synthetic_snapshots import build_snapshot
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
    Session,
    StrategyEntry,
)
from windtunnel.persistence import read_run_result
from windtunnel.run import RunError, run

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
            "windtunnel.components.portfolio_construction.equal_size:EqualSize",
            {"gross_notional": "1000"},
        ),
        risk_manager=ComponentConfig(
            "windtunnel.components.risk_manager.pass_through:PassThrough", {}
        ),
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


def test_a_run_failing_after_the_first_step_leaves_nothing(
    data_root: Path, snapshot_id: str
) -> None:
    # An open on the period end has its (1, open) fill slot after the period end (#55).
    schedule = ({"session": S4, "intents": (open_intent("late", "AAA", 1.0),)},)
    with pytest.raises(RuntimeError, match="after the period end"):
        run(make_config(snapshot_id, schedule), data_root=data_root)
    assert visible_entries(data_root / "runs") == []


def test_the_same_run_id_twice_fails_before_the_first_step(
    data_root: Path, snapshot_id: str
) -> None:
    config = make_config(snapshot_id, LONG_AND_SHORT)
    completed = run(config, data_root=data_root)
    with pytest.raises(RunError, match="already exists"):
        run(config, data_root=data_root)
    assert visible_entries(data_root / "runs") == [completed.run_id]


@pytest.mark.parametrize(
    ("intents", "message"),
    [
        ((open_intent("x", "CCC", 1.0),), "outside the universe"),
        ((open_intent("x", "AAA", 1.0, strength=0.0),), "strength"),
        ((open_intent("x", "AAA", 0.0),), "all-zero"),
        ((open_intent("x", "AAA", 1.0), open_intent("x", "BBB", 1.0)), "more than one record"),
        ((open_intent("x", "AAA", 1.0), open_intent("y", "AAA", -1.0)), "internal cross"),
    ],
    ids=["unknown-instrument", "strength", "zero-weights", "duplicate", "cross"],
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


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"backend": "nautilus"}, "unknown backend"),
        ({"fill_convention": FillConvention(1, PriceField.CLOSE)}, "fill convention"),
    ],
)
def test_unsupported_settings_fail_before_the_first_step(
    data_root: Path, snapshot_id: str, changes: dict[str, Any], message: str
) -> None:
    with pytest.raises(RunError, match=message):
        run(make_config(snapshot_id, LONG_AND_SHORT, **changes), data_root=data_root)


def test_a_refit_schedule_other_than_never_fails(data_root: Path, snapshot_id: str) -> None:
    config = make_config(snapshot_id, LONG_AND_SHORT)
    entry = replace(config.strategies[0], refit_schedule=RefitSchedule.EVERY_SESSION)
    with pytest.raises(RunError, match="#56"):
        run(replace(config, strategies=(entry,)), data_root=data_root)


def test_the_data_root_comes_from_the_environment(
    data_root: Path, snapshot_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WINDTUNNEL_DATA", str(data_root))
    completed = run(make_config(snapshot_id, LONG_AND_SHORT))
    assert completed.run_dir.parent == data_root / "runs"
    monkeypatch.delenv("WINDTUNNEL_DATA")
    with pytest.raises(RunError, match="WINDTUNNEL_DATA"):
        run(make_config(snapshot_id, LONG_AND_SHORT))
