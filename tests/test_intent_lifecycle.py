"""The intent lifecycle and the Risk manager paths through Run (#59; ADR 0003, ADR 0005).

Constant prices AAA 10, BBB 20, CCC 25 on sessions S0 (history) to S4, fill convention
(1, open), zero costs, EqualSize with N = 1000 and PassThrough unless a test says
otherwise. All values are invented.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tests.cost_configs import ZERO_BORROW, ZERO_COMMISSION, ZERO_SLIPPAGE
from tests.synthetic_paths import constant, gap
from tests.synthetic_snapshots import build_snapshot
from windtunnel.kernel import (
    ComponentConfig,
    FillConvention,
    InitialCapital,
    Instrument,
    LedgerPositionRow,
    OrderRow,
    OrderStatus,
    PriceField,
    RefitSchedule,
    ResultTables,
    RunConfig,
    Session,
    StrategyEntry,
)
from windtunnel.persistence import read_run_result
from windtunnel.run import run
from windtunnel.snapshot import Bar

AAA, BBB, CCC = Instrument("AAA"), Instrument("BBB"), Instrument("CCC")
S0, S1, S2, S3, S4 = (Session(date(2026, 3, d)) for d in (2, 3, 4, 5, 6))
SESSIONS = (S0, S1, S2, S3, S4)
PRICES = {"AAA": 10.0, "BBB": 20.0, "CCC": 25.0}
FILLED, OPEN = OrderStatus.FILLED, PriceField.OPEN

EQUAL_SIZE = ComponentConfig(
    "windtunnel.components.portfolio_construction.equal_size:EqualSize",
    {"gross_notional": "1000"},
)
PASS_THROUGH = ComponentConfig("windtunnel.components.risk_manager.pass_through:PassThrough", {})
ONE_SHARE = ComponentConfig("tests.components.one_share:OneShare", {})


def legs(*pairs: tuple[str, float]) -> tuple[Any, ...]:
    return tuple({"instrument": i, "weight": w} for i, w in pairs)


def open_(intent_id: str, *pairs: tuple[str, float], strength: float = 1.0) -> Any:
    return {
        "intent_id": intent_id,
        "lifecycle": "open",
        "legs": legs(*pairs),
        "strength": strength,
        "strategy_reference": "",
    }


def update(intent_id: str, *pairs: tuple[str, float], strength: float = 1.0) -> Any:
    return {
        "intent_id": intent_id,
        "lifecycle": "update",
        "legs": legs(*pairs),
        "strength": strength,
    }


def close(intent_id: str) -> Any:
    return {"intent_id": intent_id, "lifecycle": "close"}


def schedule(*entries: tuple[Session, tuple[Any, ...]]) -> tuple[Any, ...]:
    return tuple({"session": s, "intents": intents} for s, intents in entries)


def bars(missing: dict[str, tuple[Session, ...]] | None = None) -> tuple[Bar, ...]:
    missing = missing or {}
    return tuple(
        bar
        for name, price in PRICES.items()
        for bar in gap(constant(name, SESSIONS, price), missing.get(name, ()))
    )


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path / "data"


def make_config(snapshot_id: str, entries: tuple[Any, ...], **changes: Any) -> RunConfig:
    config = RunConfig(
        config_schema_version=1,
        snapshot_id=snapshot_id,
        instruments=(AAA, BBB, CCC),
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
                params={"min_history": 1, "schedule": entries},
            ),
        ),
        portfolio_construction=EQUAL_SIZE,
        risk_manager=PASS_THROUGH,
        commission=ZERO_COMMISSION,
        borrow=ZERO_BORROW,
        slippage=ZERO_SLIPPAGE,
    )
    return replace(config, **changes) if changes else config


def run_tables(
    data_root: Path,
    entries: tuple[Any, ...],
    *,
    missing: dict[str, tuple[Session, ...]] | None = None,
    **changes: Any,
) -> ResultTables:
    snapshot_id = build_snapshot(data_root / "snapshots", SESSIONS, bars(missing))
    completed = run(make_config(snapshot_id, entries, **changes), data_root=data_root)
    return read_run_result(completed.run_dir).tables


def run_fails(
    data_root: Path,
    entries: tuple[Any, ...],
    message: str,
    *,
    missing: dict[str, tuple[Session, ...]] | None = None,
    **changes: Any,
) -> None:
    snapshot_id = build_snapshot(data_root / "snapshots", SESSIONS, bars(missing))
    with pytest.raises(RuntimeError, match=message):
        run(make_config(snapshot_id, entries, **changes), data_root=data_root)
    runs = data_root / "runs"
    assert not runs.exists() or [p for p in runs.iterdir() if not p.name.startswith(".")] == []


def positions(tables: ResultTables, session: Session) -> dict[Instrument, int]:
    return {r.instrument: r.quantity for r in tables.ledger_positions if r.session == session}


# --- update and close ---------------------------------------------------------------


A_B_TO_B_C = schedule(
    (S1, (open_("pair", ("AAA", 1.0), ("BBB", -1.0)),)),
    (S2, (update("pair", ("BBB", -1.0), ("CCC", 1.0)),)),
    (S3, (close("pair"),)),
)


def test_an_update_that_drops_and_adds_legs_and_its_close(data_root: Path) -> None:
    tables = run_tables(data_root, A_B_TO_B_C)

    # S1 open AAA +1 | BBB -1: AAA 1000 * 1/2 / 10 = 50, BBB 1000 * -1/2 / 20 = -25.
    # S2 update BBB -1 | CCC +1: BBB -25 (unchanged), CCC 1000 * 1/2 / 25 = 20, AAA
    # dropped (target 0): netting receives AAA 0 - 50 = -50, CCC 20 - 0 = 20, BBB nothing.
    # S3 close: minus the filled quantities, BBB +25 and CCC -20; AAA has none.
    assert tables.orders == (
        OrderRow(1, S1, AAA, 50, S2, OPEN, FILLED, None),
        OrderRow(2, S1, BBB, -25, S2, OPEN, FILLED, None),
        OrderRow(3, S2, AAA, -50, S3, OPEN, FILLED, None),
        OrderRow(4, S2, CCC, 20, S3, OPEN, FILLED, None),
        OrderRow(5, S3, BBB, 25, S4, OPEN, FILLED, None),
        OrderRow(6, S3, CCC, -20, S4, OPEN, FILLED, None),
    )
    assert positions(tables, S2) == {AAA: 50, BBB: -25}
    assert positions(tables, S3) == {BBB: -25, CCC: 20}
    assert positions(tables, S4) == {}
    assert {r.cash for r in tables.ledger_cash} == {Decimal("100000.00")}


def test_an_update_or_close_after_the_close_fails_the_run(data_root: Path) -> None:
    entries = (*A_B_TO_B_C, {"session": S4, "intents": (close("pair"),)})
    run_fails(
        data_root,
        entries,
        r"close of intent \('scripted', 'pair'\), which is not active: it is closed",
    )


def test_a_rejected_update_leaves_the_holdings_and_the_intent_active(data_root: Path) -> None:
    # CCC has no close at S2, so the update is unsizable; the S3 close still closes the
    # S1 holdings (BBB +25, AAA -50).
    tables = run_tables(
        data_root,
        schedule(
            (S1, (open_("pair", ("AAA", 1.0), ("BBB", -1.0)),)),
            (S2, (update("pair", ("BBB", -1.0), ("CCC", 1.0)),)),
            (S3, (close("pair"),)),
        ),
        missing={"CCC": (S2,)},
    )
    assert [(o.decision_session, o.instrument, o.quantity) for o in tables.orders] == [
        (S1, AAA, 50),
        (S1, BBB, -25),
        (S3, AAA, -50),
        (S3, BBB, 25),
    ]


def test_an_active_intent_with_zero_quantity_closes_without_orders(data_root: Path) -> None:
    # S1 open AAA (100 shares). S2 update to CCC only: AAA -100 fills at S3, CCC +40
    # expires (no open at S3). The intent stays active with zero on every leg; the S3
    # close closes it without orders, so an S4 update fails as closed.
    entries = schedule(
        (S1, (open_("x", ("AAA", 1.0)),)),
        (S2, (update("x", ("CCC", 1.0)),)),
        (S3, (close("x"),)),
    )
    tables = run_tables(data_root, entries, missing={"CCC": (S3,)})
    assert [
        (o.order_id, o.decision_session, o.instrument, o.quantity, o.status) for o in tables.orders
    ] == [
        (1, S1, AAA, 100, FILLED),
        (2, S2, AAA, -100, FILLED),
        (3, S2, CCC, 40, OrderStatus.EXPIRED),
    ]
    run_fails(
        data_root / "again",
        (*entries, {"session": S4, "intents": (update("x", ("AAA", 1.0)),)}),
        "which is not active: it is closed",
        missing={"CCC": (S3,)},
    )


# --- statuses: only an active intent takes an update or a close -----------------------


@pytest.mark.parametrize("lifecycle", ["update", "close"])
def test_an_update_or_close_of_an_intent_never_opened_fails_the_run(
    data_root: Path, lifecycle: str
) -> None:
    record = update("x", ("AAA", 1.0)) if lifecycle == "update" else close("x")
    run_fails(data_root, schedule((S1, (record,))), f"{lifecycle} of intent .* was never opened")


def test_an_update_of_a_rejected_intent_fails_the_run(data_root: Path) -> None:
    # EqualSize: BBB 1000 * 1/1001 / 20 rounds to zero shares, so the open is rejected.
    entries = schedule(
        (S1, (open_("x", ("AAA", 1000.0), ("BBB", 1.0)),)),
        (S2, (update("x", ("AAA", 1.0)),)),
    )
    run_fails(data_root, entries, "which is not active: it is rejected")


def test_a_close_of_an_expired_intent_fails_the_run(data_root: Path) -> None:
    # AAA has no bar at S2, the fill slot of the S1 open: its only allocation expires.
    entries = schedule((S1, (open_("x", ("AAA", 1.0)),)), (S2, (close("x"),)))
    run_fails(data_root, entries, "which is not active: it is expired", missing={"AAA": (S2,)})


# --- D4: every leg with a nonzero weight gets a nonzero target ------------------------


def test_a_leg_that_rounds_to_zero_shares_makes_the_open_unsizable(data_root: Path) -> None:
    # BBB 1000 * 1/1001 / 20 = 0.0499... rounds to 0 shares: the whole open is rejected,
    # AAA included; the other intent trades.
    tables = run_tables(
        data_root,
        schedule(
            (S1, (open_("x", ("AAA", 1000.0), ("BBB", 1.0)), open_("y", ("CCC", 1.0)))),
        ),
    )
    assert tables.orders == (OrderRow(1, S1, CCC, 40, S2, OPEN, FILLED, None),)


# --- one failing run per invalid-intent class -----------------------------------------


@pytest.mark.parametrize("lifecycle", ["open", "update"])
@pytest.mark.parametrize(
    ("pairs", "strength", "message"),
    [
        ((("ZZZ", 1.0),), 1.0, "outside the universe"),
        ((), 1.0, "has no legs"),
        ((("AAA", 1.0), ("AAA", -1.0)), 1.0, "two legs on one instrument"),
        ((("AAA", 0.0), ("BBB", 0.0)), 1.0, "non-finite or all-zero weights"),
        ((("AAA", 1.0),), 0.0, "strength 0.0; need > 0"),
    ],
    ids=[
        "unknown-instrument",
        "empty-legs",
        "two-legs-one-instrument",
        "zero-weights",
        "strength-zero",
    ],
)
def test_an_invalid_open_or_update_fails_the_run(
    data_root: Path, lifecycle: str, pairs: Any, strength: float, message: str
) -> None:
    if lifecycle == "open":
        entries = schedule((S1, (open_("x", *pairs, strength=strength),)))
    else:
        entries = schedule(
            (S1, (open_("x", ("AAA", 1.0)),)), (S2, (update("x", *pairs, strength=strength),))
        )
    run_fails(data_root, entries, message)


@pytest.mark.parametrize(
    "fault",
    sorted(
        f"{lc}-{f}-{v}"
        for lc in ("open", "update")
        for f in ("weight", "strength")
        for v in ("nan", "inf")
    ),
)
def test_a_non_finite_weight_or_strength_fails_the_run(data_root: Path, fault: str) -> None:
    # Run configs refuse non-finite parameters, so a test strategy emits them in code.
    strategy = StrategyEntry(
        "scripted",
        "tests.components.misbehaving_strategy:NonFiniteStrategy",
        RefitSchedule.NEVER,
        {"fault": fault},
    )
    message = "non-finite or all-zero weights" if "weight" in fault else "strength .*; need > 0"
    run_fails(data_root, (), message, strategies=(strategy,))


@pytest.mark.parametrize(
    ("entries", "message"),
    [
        (schedule((S1, (open_("", ("AAA", 1.0)),))), "intent ID must be a non-empty str"),
        (
            schedule((S1, (open_("x", ("AAA", 1.0)),)), (S2, (open_("x", ("BBB", 1.0)),))),
            "whose ID was already used",
        ),
        (
            schedule(
                (S1, (open_("x", ("AAA", 1.0)),)), (S2, (update("x", ("AAA", 1.0)), close("x")))
            ),
            "more than one record for intent",
        ),
    ],
    ids=["empty-id", "reused-id", "two-records"],
)
def test_an_invalid_record_fails_the_run(
    data_root: Path, entries: tuple[Any, ...], message: str
) -> None:
    run_fails(data_root, entries, message)


def test_positions_follow_the_filled_quantities(data_root: Path) -> None:
    # A reducing update (drop BBB) passes without a Risk manager decision under OneShare.
    tables = run_tables(
        data_root,
        schedule(
            (S1, (open_("x", ("AAA", 1.0), ("BBB", -1.0)),)),
            (S2, (update("x", ("AAA", 1.0)),)),
        ),
        portfolio_construction=ONE_SHARE,
    )
    assert positions(tables, S3) == {AAA: 1}
    assert positions(tables, S4) == {AAA: 1}
    assert [r for r in tables.ledger_positions if r.session == S2] == [
        LedgerPositionRow(S2, AAA, 1, Decimal("10.000000"), False),
        LedgerPositionRow(S2, BBB, -1, Decimal("20.000000"), False),
    ]


# --- Risk manager paths ---------------------------------------------------------------

SCRIPTED_RM = "tests.components.scripted_risk_manager"


def scripted_rm(*entries: Any) -> ComponentConfig:
    return ComponentConfig(f"{SCRIPTED_RM}:ScriptedRiskManager", {"schedule": entries})


def scale(session: Session, intent_id: str, factor: float, reason: str = "scripted cap") -> Any:
    return {
        "session": session,
        "strategy_id": "scripted",
        "intent_id": intent_id,
        "fate": "scaled",
        "factor": factor,
        "reason": reason,
    }


def veto(session: Session, intent_id: str, reason: str = "scripted veto") -> Any:
    return {
        "session": session,
        "strategy_id": "scripted",
        "intent_id": intent_id,
        "fate": "vetoed",
        "reason": reason,
    }


def pass_(session: Session, intent_id: str) -> Any:
    return {"session": session, "strategy_id": "scripted", "intent_id": intent_id, "fate": "passed"}


RATIO_CHANGE = schedule(
    (S1, (open_("pair", ("AAA", 1.0), ("BBB", -1.0)),)),
    (S2, (update("pair", ("AAA", 1.0), ("BBB", -3.0)),)),
)


def test_a_scaled_ratio_changing_update_matches_the_hand_derived_values(data_root: Path) -> None:
    # ADR 0003, required test 2.
    tables = run_tables(data_root, RATIO_CHANGE, risk_manager=scripted_rm(scale(S2, "pair", 0.75)))

    # S1 open AAA +1 | BBB -1: targets 50 and -25, passed (unscheduled), filled at S2.
    # S2 update AAA +1 | BBB -3, sum |w| = 4: target AAA 1000 * 1/4 / 10 = 25, BBB
    # 1000 * -3/4 / 20 = -37.5 -> -37. Proposed order (25 - 50, -37 + 25) = (-25, -12);
    # BBB grows, so non-reducing. f = 0.75 on the target: AAA trunc(18.75) = 18, BBB
    # trunc(-27.75) = -27 (half-even would give 19 and -28, floor -28). Netting receives
    # (18 - 50, -27 + 25) = (-32, -2); scaling the change would give (-18.75, -9).
    assert tables.orders == (
        OrderRow(1, S1, AAA, 50, S2, OPEN, FILLED, None),
        OrderRow(2, S1, BBB, -25, S2, OPEN, FILLED, None),
        OrderRow(3, S2, AAA, -32, S3, OPEN, FILLED, None),
        OrderRow(4, S2, BBB, -2, S3, OPEN, FILLED, None),
    )
    assert positions(tables, S3) == positions(tables, S4) == {AAA: 18, BBB: -27}
    # S3: 100000.00 + 32 * 10 + 2 * 20 = 100360.00.
    assert [r.cash for r in tables.ledger_cash] == [Decimal("100000.00")] * 2 + [
        Decimal("100360.00")
    ] * 2


def test_a_leg_whose_scaled_end_state_rounds_to_zero_vetoes_the_intent(data_root: Path) -> None:
    # f = 1/32: AAA 50 / 32 = 1.5625 -> 1, BBB -25 / 32 = -0.78125 -> 0 on a nonzero
    # target: vetoed, nothing trades, and the intent is final (vetoed).
    entries = schedule((S1, (open_("pair", ("AAA", 1.0), ("BBB", -1.0)),)))
    tables = run_tables(data_root, entries, risk_manager=scripted_rm(scale(S1, "pair", 0.03125)))
    assert tables.orders == ()
    run_fails(
        data_root / "again",
        (*entries, {"session": S2, "intents": (update("pair", ("AAA", 1.0)),)}),
        "which is not active: it is vetoed",
        risk_manager=scripted_rm(scale(S1, "pair", 0.03125)),
    )


def test_a_vetoed_open_is_final(data_root: Path) -> None:
    entries = schedule((S1, (open_("x", ("AAA", 1.0)),)), (S2, (close("x"),)))
    run_fails(
        data_root,
        entries,
        "which is not active: it is vetoed",
        risk_manager=scripted_rm(veto(S1, "x")),
    )


def test_a_vetoed_mixed_update_leaves_the_holdings_unchanged(data_root: Path) -> None:
    # OneShare: open AAA +1 | BBB -1. The update drops AAA (reducing leg) and adds CCC
    # (growing leg): mixed, so the Risk manager decides; its veto blocks the AAA
    # reduction too (ADR 0003, Scaling and rounding).
    tables = run_tables(
        data_root,
        schedule(
            (S1, (open_("x", ("AAA", 1.0), ("BBB", -1.0)),)),
            (S2, (update("x", ("BBB", -1.0), ("CCC", 1.0)),)),
        ),
        portfolio_construction=ONE_SHARE,
        risk_manager=scripted_rm(veto(S2, "x")),
    )
    assert [o.decision_session for o in tables.orders] == [S1, S1]
    assert positions(tables, S4) == {AAA: 1, BBB: -1}


# --- the reducing classification (OneShare: every leg one share) ----------------------


@pytest.mark.parametrize(
    ("update_pairs", "reducing"),
    [
        ((("AAA", 1.0),), True),  # BBB dropped: -1 -> 0, AAA unchanged
        ((("AAA", 1.0), ("BBB", -1.0)), True),  # every leg unchanged (D2)
        ((("AAA", -1.0), ("BBB", -1.0)), False),  # AAA flips 1 -> -1
        ((("AAA", 1.0), ("CCC", 1.0)), False),  # BBB dropped, CCC grows 0 -> 1
    ],
    ids=["drop-leg", "unchanged", "flip", "drop-and-add"],
)
def test_the_reducing_classification(data_root: Path, update_pairs: Any, reducing: bool) -> None:
    # A scheduled veto on the update: a reducing update must get no decision, so the
    # guard fails the run; a non-reducing one is vetoed and nothing trades at S2.
    entries = schedule(
        (S1, (open_("x", ("AAA", 1.0), ("BBB", -1.0)),)), (S2, (update("x", *update_pairs),))
    )
    changes: dict[str, Any] = {
        "portfolio_construction": ONE_SHARE,
        "risk_manager": scripted_rm(veto(S2, "x")),
    }
    if reducing:
        run_fails(data_root, entries, "decided on the reducing update", **changes)
        tables = run_tables(
            data_root / "unscheduled",
            entries,
            portfolio_construction=ONE_SHARE,
            risk_manager=scripted_rm(),
        )
        assert positions(tables, S4) == {Instrument(i): 1 if w > 0 else -1 for i, w in update_pairs}
    else:
        tables = run_tables(data_root, entries, **changes)
        assert [o.decision_session for o in tables.orders] == [S1, S1]


# --- the guard ------------------------------------------------------------------------


def test_a_risk_manager_decision_on_a_close_fails_the_run(data_root: Path) -> None:
    entries = schedule((S1, (open_("x", ("AAA", 1.0)),)), (S2, (close("x"),)))
    run_fails(
        data_root,
        entries,
        "decided on the close of intent",
        risk_manager=scripted_rm(pass_(S2, "x")),
    )


def test_a_risk_manager_scaling_a_reducing_update_fails_the_run(data_root: Path) -> None:
    entries = schedule(
        (S1, (open_("x", ("AAA", 1.0), ("BBB", -1.0)),)), (S2, (update("x", ("AAA", 1.0)),))
    )
    run_fails(
        data_root,
        entries,
        "decided on the reducing update of intent",
        portfolio_construction=ONE_SHARE,
        risk_manager=scripted_rm(scale(S2, "x", 0.5)),
    )


@pytest.mark.parametrize("factor", [0.0, 1.0, 1.5, -0.5])
def test_a_scale_factor_outside_the_open_unit_interval_fails_the_run(
    data_root: Path, factor: float
) -> None:
    entries = schedule((S1, (open_("x", ("AAA", 1.0)),)))
    run_fails(
        data_root,
        entries,
        "a scale factor lies in \\(0, 1\\)",
        risk_manager=scripted_rm(scale(S1, "x", factor)),
    )


@pytest.mark.parametrize("fate", ["scaled", "vetoed"])
def test_a_scale_or_veto_without_a_reason_fails_the_run(data_root: Path, fate: str) -> None:
    entry = scale(S1, "x", 0.5, reason="") if fate == "scaled" else veto(S1, "x", reason="")
    entries = schedule((S1, (open_("x", ("AAA", 1.0)),)))
    run_fails(data_root, entries, "without a reason", risk_manager=scripted_rm(entry))


def test_a_risk_manager_cannot_enlarge_a_target(data_root: Path) -> None:
    risk_manager = ComponentConfig(
        "tests.components.misbehaving:MisbehavingRiskManager", {"fault": "enlarge_target"}
    )
    snapshot_id = build_snapshot(data_root / "snapshots", SESSIONS, bars())
    config = make_config(
        snapshot_id, schedule((S1, (open_("x", ("AAA", 1.0)),))), risk_manager=risk_manager
    )
    with pytest.raises(TypeError, match="does not support item assignment"):
        run(config, data_root=data_root)


def test_the_risk_manager_receives_the_processing_order(data_root: Path) -> None:
    # OneShare. S1 opens c (AAA), u (BBB), r (CCC). S2 emits: open "o" (CCC), close "c",
    # update "u" flipping BBB (non-reducing) and update "r" with CCC unchanged (reducing).
    # ADR 0003: closes and reducing updates first, then the rest, each in emission order.
    entries = schedule(
        (S1, (open_("c", ("AAA", 1.0)), open_("u", ("BBB", 1.0)), open_("r", ("CCC", 1.0)))),
        (
            S2,
            (
                open_("o", ("CCC", 1.0)),
                close("c"),
                update("u", ("BBB", -1.0)),
                update("r", ("CCC", 1.0)),
            ),
        ),
    )
    risk_manager = ComponentConfig(
        f"{SCRIPTED_RM}:OrderCheckingRiskManager",
        {
            "schedule": (),
            "expected_review_orders": (
                {"session": S1, "intent_ids": ("c", "u", "r")},
                {"session": S2, "intent_ids": ("c", "r", "o", "u")},
            ),
        },
    )
    tables = run_tables(
        data_root, entries, portfolio_construction=ONE_SHARE, risk_manager=risk_manager
    )
    # S2: AAA -1 (close c), BBB -2 (u flips), CCC +1 (open o; r has no change).
    assert [(o.instrument, o.quantity) for o in tables.orders if o.decision_session == S2] == [
        (AAA, -1),
        (BBB, -2),
        (CCC, 1),
    ]
