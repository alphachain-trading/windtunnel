"""The intent book and the feedback through Run (#60; ADR 0005, Intent book, Feedback).

Every test runs the expectation-checking Scripted strategy, which fails the run when its
feedback or intent book differs from the hand-derived values in its parameters. Fill
convention (1, open), zero slippage and borrow, EqualSize and PassThrough unless a test
says otherwise. All tickers and prices are invented.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tests.components.misrouting_backend import DoubledCommissionBackend, DroppedCommissionBackend
from tests.cost_configs import ZERO_BORROW, ZERO_COMMISSION, ZERO_SLIPPAGE, commission
from tests.synthetic_snapshots import build_snapshot
from windtunnel.kernel import (
    AllocationKind,
    AllocationOutcome,
    AllocationRow,
    ComponentConfig,
    ExpiryReason,
    FillConvention,
    InitialCapital,
    Instrument,
    PriceField,
    RefitSchedule,
    ResultTables,
    RunConfig,
    Session,
    StrategyEntry,
)
from windtunnel.persistence import read_run_result
from windtunnel.run import run
from windtunnel.run.backend_registry import BACKENDS
from windtunnel.snapshot import Bar

AAA, BBB, CCC = Instrument("AAA"), Instrument("BBB"), Instrument("CCC")
S0, S1, S2, S3, S4, S5, S6 = (Session(date(2026, 3, d)) for d in (2, 3, 4, 5, 6, 9, 10))
SESSIONS = (S0, S1, S2, S3, S4, S5, S6)

CHECKING = "tests.components.scripted_strategy:ExpectationCheckingStrategy"
SCRIPTED_RM = "tests.components.scripted_risk_manager:ScriptedRiskManager"
PASS_THROUGH = ComponentConfig("windtunnel.components.risk_manager:PassThrough", {})
# IbkrFixed with a brokerage of 0.01 per share (capped at 100 % of the trade value),
# every other fee 0: the commission of a fill is 0.01 * |quantity|.
PER_SHARE = commission(per_share="0.01", max_pct_of_trade_value="1")
MISSING_PRICE = str(ExpiryReason.MISSING_PRICE)


def equal_size(gross_notional: str) -> ComponentConfig:
    return ComponentConfig(
        "windtunnel.components.portfolio_construction:EqualSize",
        {"gross_notional": gross_notional},
    )


# --- price paths ----------------------------------------------------------------------


def bar(name: str, session: Session, open_: float | None, close: float | None) -> Bar:
    prices = [p for p in (open_, close) if p is not None]
    high, low = (max(prices), min(prices)) if prices else (None, None)
    return Bar(Instrument(name), session, open_, high, low, close, 1000.0)


def constant(name: str, price: float, missing: tuple[Session, ...] = ()) -> tuple[Bar, ...]:
    """One bar per session at `price`; a missing session has no bar."""
    return tuple(bar(name, s, price, price) for s in SESSIONS if s not in missing)


# --- records and expectations ---------------------------------------------------------


def legs(*pairs: tuple[str, float]) -> tuple[Any, ...]:
    return tuple({"instrument": i, "weight": w} for i, w in pairs)


def open_(intent_id: str, *pairs: tuple[str, float], reference: str = "") -> Any:
    return {
        "intent_id": intent_id,
        "lifecycle": "open",
        "legs": legs(*pairs),
        "strength": 1.0,
        "strategy_reference": reference,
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


def record(
    intent_id: str, lifecycle: str, *allocations: Any, fate: str = "passed", **extra: Any
) -> Any:
    """Expected feedback of one record; `extra` holds `factor` and `reason`."""
    return {
        "intent_id": intent_id,
        "lifecycle": lifecycle,
        "fate": fate,
        "allocations": allocations,
        **extra,
    }


def filled(instrument: str, quantity: int, price: str, share: str, kind: str = "market") -> Any:
    return {
        "outcome": "filled",
        "instrument": instrument,
        "kind": kind,
        "quantity": quantity,
        "price": price,
        "commission_share": share,
    }


def expired(instrument: str, quantity: int, reason: str, kind: str = "market") -> Any:
    return {
        "outcome": "expired",
        "instrument": instrument,
        "kind": kind,
        "quantity": quantity,
        "reason": reason,
    }


def book_leg(
    instrument: str,
    weight: float | None,
    quantity: int,
    average: str | None,
    realized: str,
    commission_: str,
) -> Any:
    return {
        "instrument": instrument,
        "weight": "" if weight is None else weight,
        "filled_quantity": quantity,
        "average_entry_price": "" if average is None else average,
        "realized_pnl": realized,
        "commission": commission_,
    }


def entry(
    intent_id: str,
    status: str,
    strength: float | None,
    legs_: tuple[Any, ...],
    pnl: str,
    *,
    stale: bool = False,
    opened: Session = S1,
    reference: str = "",
) -> Any:
    return {
        "intent_id": intent_id,
        "strategy_reference": reference,
        "status": status,
        "open_session": opened,
        "strength": "" if strength is None else strength,
        "legs": legs_,
        "intent_pnl": pnl,
        "stale": stale,
    }


def expect(session: Session, feedback: tuple[Any, ...], book: tuple[Any, ...]) -> Any:
    return {"session": session, "feedback": feedback, "intent_book": book}


# --- running --------------------------------------------------------------------------


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path / "data"


def make_config(
    snapshot_id: str,
    instruments: tuple[Instrument, ...],
    schedule: tuple[Any, ...],
    expectations: tuple[Any, ...],
    **changes: Any,
) -> RunConfig:
    config = RunConfig(
        config_schema_version=1,
        snapshot_id=snapshot_id,
        instruments=instruments,
        history_start=S0,
        period_start=S1,
        period_end=SESSIONS[-1],
        fill_convention=FillConvention(1, PriceField.OPEN),
        backend="native",
        initial_capital=InitialCapital(Decimal("100000.00"), "USD"),
        strategies=(
            StrategyEntry(
                id="scripted",
                component=CHECKING,
                refit_schedule=RefitSchedule.NEVER,
                params={
                    "min_history": 1,
                    "schedule": tuple(
                        {"session": s, "intents": intents} for s, intents in schedule
                    ),
                    "expectations": expectations,
                },
            ),
        ),
        portfolio_construction=equal_size("1000"),
        risk_manager=PASS_THROUGH,
        commission=ZERO_COMMISSION,
        borrow=ZERO_BORROW,
        slippage=ZERO_SLIPPAGE,
    )
    return replace(config, **changes) if changes else config


def run_tables(
    data_root: Path,
    bars: tuple[Bar, ...],
    schedule: tuple[Any, ...],
    expectations: tuple[Any, ...],
    **changes: Any,
) -> ResultTables:
    instruments = tuple(sorted({b.instrument for b in bars}))
    snapshot_id = build_snapshot(data_root / "snapshots", SESSIONS, bars)
    config = make_config(snapshot_id, instruments, schedule, expectations, **changes)
    return read_run_result(run(config, data_root=data_root).run_dir).tables


def run_fails(
    data_root: Path,
    bars: tuple[Bar, ...],
    schedule: tuple[Any, ...],
    expectations: tuple[Any, ...],
    message: str,
    **changes: Any,
) -> str:
    with pytest.raises(BaseException, match=message) as failure:
        run_tables(data_root, bars, schedule, expectations, **changes)
    runs = data_root / "runs"
    assert not runs.exists() or [p for p in runs.iterdir() if not p.name.startswith(".")] == []
    return str(failure.value)


# --- hand-verifiable case A: an expiry because the price at the fill slot is missing ---


def test_an_expiry_for_a_missing_price_in_the_allocations_feedback_and_book(
    data_root: Path,
) -> None:
    # ADR 0007, Hand-verifiable cases. AAA 10 and BBB 20 throughout, AAA has no bar at S2;
    # EqualSize N = 1000, commission 0.01 per share.
    # S1: open a (AAA, reference "cand-1"): 1000 / 10 = 100 AAA, order 1; open b (BBB):
    # 1000 / 20 = 50 BBB, order 2.
    # S2 fill slot: order 1 expires, "missing price"; order 2 fills 50 at 20.000000 with
    # commission 50 * 0.01 = 0.50.
    # Book at S2: a expired (final, with a record at S1), its leg AAA unfilled: quantity
    # 0, no average, PnL 0.00. AAA's mark at S2 is stale (last close of S1), but the leg
    # holds nothing, so the Intent PnL is not stale. b active: unrealized
    # (20.00 - 20.000000) * 50 = 0.00, PnL 0.00 - 0.50 = -0.50.
    # Book at S3: only b, since a had no record at S2; the feedback is empty.
    a_expired = entry(
        "a",
        "expired",
        1.0,
        (book_leg("AAA", 1.0, 0, None, "0.00", "0.00"),),
        "0.00",
        reference="cand-1",
    )
    b_active = entry(
        "b", "active", 1.0, (book_leg("BBB", 1.0, 50, "20.000000", "0.00", "0.50"),), "-0.50"
    )
    tables = run_tables(
        data_root,
        constant("AAA", 10.0, missing=(S2,)) + constant("BBB", 20.0),
        ((S1, (open_("a", ("AAA", 1.0), reference="cand-1"), open_("b", ("BBB", 1.0)))),),
        (
            expect(S1, (), ()),
            expect(
                S2,
                (
                    record("a", "open", expired("AAA", 100, MISSING_PRICE)),
                    record("b", "open", filled("BBB", 50, "20.000000", "0.50")),
                ),
                (a_expired, b_active),
            ),
            expect(S3, (), (b_active,)),
        ),
        commission=PER_SHARE,
    )
    assert tables.allocations == (
        AllocationRow(
            "scripted",
            "a",
            S1,
            AAA,
            AllocationKind.MARKET,
            100,
            1,
            S2,
            AllocationOutcome.EXPIRED,
            ExpiryReason.MISSING_PRICE,
            None,
            Decimal("0.00"),
        ),
        AllocationRow(
            "scripted",
            "b",
            S1,
            BBB,
            AllocationKind.MARKET,
            50,
            2,
            S2,
            AllocationOutcome.FILLED,
            None,
            Decimal("20.000000"),
            Decimal("0.50"),
        ),
    )


# --- hand-verifiable case B: open, growth, partial reduction, stale mark ---------------

# AAA (open, close) per session; the close of S4 is missing.
CASE_B = (
    bar("AAA", S0, 11.80, 11.80),
    bar("AAA", S1, 11.80, 11.80),
    bar("AAA", S2, 10.00, 10.00),
    bar("AAA", S3, 10.01, 16.00),
    bar("AAA", S4, 15.50, None),
)


def test_an_open_a_growth_and_a_partial_reduction_in_the_intent_book(data_root: Path) -> None:
    # EqualSize N = 640, commission 0.01 per share; every record restates AAA 1.0, so
    # each update re-sizes at the decision's close (D7 on #60).
    # S1: open, 640 / 11.80 = 54.24 -> 54; fills at the S2 open, +54 at 10.00, 0.54.
    # S2: update, 640 / 10.00 = 64, +10, growing, passed; fills at the S3 open at 10.01,
    #   0.10.
    # S3: update, 640 / 16.00 = 40, -24, reducing; fills at the S4 open at 15.50, 0.24.
    # Book at S2: 54 at 10.000000; unrealized (10.00 - 10.000000) * 54 = 0.00;
    #   PnL -0.54.
    # Book at S3: average (54 * 10.00 + 10 * 10.01) / 64 = 640.10 / 64 = 10.0015625, a
    #   tie at the 7th digit, half-even 10.001562; commission 0.64; unrealized
    #   (16.00 - 10.001562) * 64 = 383.900032 -> 383.90; PnL 383.90 - 0.64 = 383.26.
    # Book at S4: 40, average unchanged; realized (10.001562 - 15.50) * (-24) =
    #   131.962512 -> 131.96; commission 0.88; close S4 missing, so the mark is the
    #   close of S3, 16.00, stale: unrealized (16.00 - 10.001562) * 40 = 239.93752 ->
    #   239.94; PnL 131.96 + 239.94 - 0.88 = 371.02, stale.
    run_tables(
        data_root,
        CASE_B,
        (
            (S1, (open_("a", ("AAA", 1.0)),)),
            (S2, (update("a", ("AAA", 1.0)),)),
            (S3, (update("a", ("AAA", 1.0)),)),
        ),
        (
            expect(S1, (), ()),
            expect(
                S2,
                (record("a", "open", filled("AAA", 54, "10.000000", "0.54")),),
                (
                    entry(
                        "a",
                        "active",
                        1.0,
                        (book_leg("AAA", 1.0, 54, "10.000000", "0.00", "0.54"),),
                        "-0.54",
                    ),
                ),
            ),
            expect(
                S3,
                (record("a", "update", filled("AAA", 10, "10.010000", "0.10")),),
                (
                    entry(
                        "a",
                        "active",
                        1.0,
                        (book_leg("AAA", 1.0, 64, "10.001562", "0.00", "0.64"),),
                        "383.26",
                    ),
                ),
            ),
            expect(
                S4,
                (record("a", "update", filled("AAA", -24, "15.500000", "0.24")),),
                (
                    entry(
                        "a",
                        "active",
                        1.0,
                        (book_leg("AAA", 1.0, 40, "10.001562", "131.96", "0.88"),),
                        "371.02",
                        stale=True,
                    ),
                ),
            ),
        ),
        period_end=S4,
        portfolio_construction=equal_size("640"),
        commission=PER_SHARE,
    )


# --- weights and strength in force (D3, D8 on #60) -------------------------------------


def scripted_rm(*entries: Any) -> ComponentConfig:
    return ComponentConfig(SCRIPTED_RM, {"schedule": entries})


def test_weights_and_strength_in_force_skip_rejected_and_vetoed_records(data_root: Path) -> None:
    # AAA 10, BBB 20, CCC 25 (no bar at S3), N = 1000, zero costs.
    # S1 open a (AAA 1.0): 100 AAA at 10.
    # S2 update a (AAA 1.0, BBB 1.0), strength 2.0, scaled by 0.5: targets AAA 50, BBB 25,
    #   end states AAA 25, BBB trunc(12.5) = 12; orders AAA -75, BBB +12. The weights and
    #   strength in force are the record's own, not its end state.
    # S3 update a (CCC 1.0), strength 3.0: no close for CCC, rejected as unsizable.
    # S4 update a (CCC 1.0), strength 4.0: vetoed.
    # Both leave weights and strength in force unchanged (AAA 1.0, BBB 1.0, strength 2.0).
    # S5 close a: AAA -25, BBB -12, filled at the S6 open; at S6 a is closed, no strength,
    #   no weights, every leg at 0. Constant prices: every PnL is 0.00.
    in_force = (
        book_leg("AAA", 1.0, 25, "10.000000", "0.00", "0.00"),
        book_leg("BBB", 1.0, 12, "20.000000", "0.00", "0.00"),
    )
    unsizable = "no close for CCC at decision time"
    run_tables(
        data_root,
        constant("AAA", 10.0) + constant("BBB", 20.0) + constant("CCC", 25.0, missing=(S3,)),
        (
            (S1, (open_("a", ("AAA", 1.0)),)),
            (S2, (update("a", ("AAA", 1.0), ("BBB", 1.0), strength=2.0),)),
            (S3, (update("a", ("CCC", 1.0), strength=3.0),)),
            (S4, (update("a", ("CCC", 1.0), strength=4.0),)),
            (S5, (close("a"),)),
        ),
        (
            expect(
                S3,
                (
                    record(
                        "a",
                        "update",
                        filled("AAA", -75, "10.000000", "0.00"),
                        filled("BBB", 12, "20.000000", "0.00"),
                        fate="scaled",
                        factor=0.5,
                        reason="scripted cap",
                    ),
                ),
                (entry("a", "active", 2.0, in_force, "0.00"),),
            ),
            expect(
                S4,
                (record("a", "update", fate="rejected_unsizable", reason=unsizable),),
                (entry("a", "active", 2.0, in_force, "0.00"),),
            ),
            expect(
                S5,
                (record("a", "update", fate="vetoed", reason="scripted veto"),),
                (entry("a", "active", 2.0, in_force, "0.00"),),
            ),
            expect(
                S6,
                (
                    record(
                        "a",
                        "close",
                        filled("AAA", -25, "10.000000", "0.00"),
                        filled("BBB", -12, "20.000000", "0.00"),
                    ),
                ),
                (
                    entry(
                        "a",
                        "closed",
                        None,
                        (
                            book_leg("AAA", None, 0, None, "0.00", "0.00"),
                            book_leg("BBB", None, 0, None, "0.00", "0.00"),
                        ),
                        "0.00",
                    ),
                ),
            ),
        ),
        risk_manager=scripted_rm(
            {
                "session": S2,
                "strategy_id": "scripted",
                "intent_id": "a",
                "fate": "scaled",
                "factor": 0.5,
                "reason": "scripted cap",
            },
            {
                "session": S4,
                "strategy_id": "scripted",
                "intent_id": "a",
                "fate": "vetoed",
                "reason": "scripted veto",
            },
        ),
    )


# --- a dropped leg stays, a re-added leg restarts its average ---------------------------


def test_a_dropped_leg_keeps_its_pnl_and_a_re_added_leg_restarts_its_average(
    data_root: Path,
) -> None:
    # BBB 20 throughout; AAA (open, close): S0-S2 10/10, S3 12/12.50, S4 11/11.
    # S1 open a (AAA 1.0): 100 AAA, filled at the S2 open at 10.00.
    # S2 update a (BBB 1.0): AAA dropped, -100 at the S3 open at 12.00, realized
    #   (10.00 - 12.00) * (-100) = 200.00; BBB +50 at 20.00.
    # Book at S3: BBB first (the record's leg), then the dropped AAA with weight none,
    #   quantity 0, no average and its realized 200.00; PnL 200.00.
    # S3 update a (AAA 1.0, BBB 1.0): AAA 500 / 12.50 = 40, BBB 500 / 20 = 25; AAA +40 at
    #   the S4 open at 11.00, BBB -25. The re-added AAA restarts at 11.000000, not at a
    #   blend with the old 10.00. Book at S4: unrealized (11.00 - 11.00) * 40 = 0.00 and
    #   (20.00 - 20.00) * 25 = 0.00; PnL 200.00.
    aaa = (
        bar("AAA", S0, 10.0, 10.0),
        bar("AAA", S1, 10.0, 10.0),
        bar("AAA", S2, 10.0, 10.0),
        bar("AAA", S3, 12.0, 12.5),
        bar("AAA", S4, 11.0, 11.0),
    )
    run_tables(
        data_root,
        aaa + constant("BBB", 20.0)[:5],
        (
            (S1, (open_("a", ("AAA", 1.0)),)),
            (S2, (update("a", ("BBB", 1.0)),)),
            (S3, (update("a", ("AAA", 1.0), ("BBB", 1.0)),)),
        ),
        (
            expect(
                S3,
                (
                    record(
                        "a",
                        "update",
                        filled("AAA", -100, "12.000000", "0.00"),
                        filled("BBB", 50, "20.000000", "0.00"),
                    ),
                ),
                (
                    entry(
                        "a",
                        "active",
                        1.0,
                        (
                            book_leg("BBB", 1.0, 50, "20.000000", "0.00", "0.00"),
                            book_leg("AAA", None, 0, None, "200.00", "0.00"),
                        ),
                        "200.00",
                    ),
                ),
            ),
            expect(
                S4,
                (
                    record(
                        "a",
                        "update",
                        filled("AAA", 40, "11.000000", "0.00"),
                        filled("BBB", -25, "20.000000", "0.00"),
                    ),
                ),
                (
                    entry(
                        "a",
                        "active",
                        1.0,
                        (
                            book_leg("AAA", 1.0, 40, "11.000000", "200.00", "0.00"),
                            book_leg("BBB", 1.0, 25, "20.000000", "0.00", "0.00"),
                        ),
                        "200.00",
                    ),
                ),
            ),
        ),
        period_end=S4,
    )


# --- guards ---------------------------------------------------------------------------


def test_a_wrong_expectation_fails_the_run_with_expected_and_actual(data_root: Path) -> None:
    # Case B's book at S2 with a wrong average entry price.
    message = run_fails(
        data_root,
        (*CASE_B[:3], bar("AAA", S3, 10.0, 10.0)),
        ((S1, (open_("a", ("AAA", 1.0)),)),),
        (
            expect(
                S2,
                (record("a", "open", filled("AAA", 54, "10.000000", "0.00")),),
                (
                    entry(
                        "a",
                        "active",
                        1.0,
                        (book_leg("AAA", 1.0, 54, "10.000001", "0.00", "0.00"),),
                        "0.00",
                    ),
                ),
            ),
        ),
        "intent book mismatch",
        period_end=S3,
        portfolio_construction=equal_size("640"),
    )
    assert "Decimal('10.000001')" in message.split("actual")[0]
    assert "Decimal('10.000000')" in message.split("actual")[1]


@pytest.mark.parametrize(
    ("backend", "message"),
    [
        (DroppedCommissionBackend, "fill 1 has no attributed commission"),
        (DoubledCommissionBackend, "commission for fill 1 is already attributed"),
    ],
)
def test_a_misrouted_commission_fails_the_run(
    data_root: Path, monkeypatch: pytest.MonkeyPatch, backend: type, message: str
) -> None:
    # D1, D11, D12 on #60: a fill whose commission never reaches Order management must
    # not reach the intent book; a second report fails at once.
    monkeypatch.setitem(BACKENDS, "misrouting", backend)
    run_fails(
        data_root,
        constant("AAA", 10.0),
        ((S1, (open_("a", ("AAA", 1.0)),)),),
        (),
        message,
        backend="misrouting",
    )


# --- Portfolio construction and the Risk manager receive the intent book (#113) ----------

BOOK_SIZE = "tests.components.book_checking:BookCheckingSize"
BOOK_RM = "tests.components.book_checking:BookCheckingRiskManager"


def _scenario_s_books() -> tuple[Any, Any]:
    """The books of scenario S at S2 and S3 (case A's S2 values, hand-verified above).

    Bars: AAA 10 (no bar at S2) and BBB 20 throughout; EqualSize N = 1000, commission 0.01 per
    share. S1: open a (AAA, "cand-1") and b (BBB). S2: open c (BBB). S3: open d (BBB).
    S2: a expired (its AAA order has no price), b active, 50 BBB at 20.000000, commission 0.50,
    PnL -0.50. S3: b as before, c active (opened S2): 50 BBB at 20.000000, commission 0.50,
    PnL -0.50; a is gone, its last record being at S1.
    """
    a_expired = entry(
        "a",
        "expired",
        1.0,
        (book_leg("AAA", 1.0, 0, None, "0.00", "0.00"),),
        "0.00",
        reference="cand-1",
    )
    b_active = entry(
        "b", "active", 1.0, (book_leg("BBB", 1.0, 50, "20.000000", "0.00", "0.50"),), "-0.50"
    )
    c_active = entry(
        "c",
        "active",
        1.0,
        (book_leg("BBB", 1.0, 50, "20.000000", "0.00", "0.50"),),
        "-0.50",
        opened=S2,
    )
    return (a_expired, b_active), (b_active, c_active)


SCENARIO_S_SCHEDULE = (
    (S1, (open_("a", ("AAA", 1.0), reference="cand-1"), open_("b", ("BBB", 1.0)))),
    (S2, (open_("c", ("BBB", 1.0)),)),
    (S3, (open_("d", ("BBB", 1.0)),)),
)


def _books(session: Session, *entries: Any) -> Any:
    return {"session": session, "intent_books": {"scripted": entries}}


def _scenario_s(size_books: tuple[Any, ...], review_books: tuple[Any, ...]) -> dict[str, Any]:
    """The arguments of `run_tables` / `run_fails` for scenario S.

    Every expected session has an `open`, so `size` and `review` are called on it (a session
    without records would skip the check silently).
    """
    at_s2, at_s3 = _scenario_s_books()
    return {
        "bars": constant("AAA", 10.0, missing=(S2,)) + constant("BBB", 20.0),
        "schedule": SCENARIO_S_SCHEDULE,
        "expectations": (
            expect(S1, (), ()),
            expect(
                S2,
                (
                    record("a", "open", expired("AAA", 100, MISSING_PRICE)),
                    record("b", "open", filled("BBB", 50, "20.000000", "0.50")),
                ),
                at_s2,
            ),
            expect(
                S3,
                (record("c", "open", filled("BBB", 50, "20.000000", "0.50")),),
                at_s3,
            ),
        ),
        "commission": PER_SHARE,
        "portfolio_construction": ComponentConfig(
            BOOK_SIZE, {"gross_notional": "1000", "expected_intent_books": size_books}
        ),
        "risk_manager": ComponentConfig(BOOK_RM, {"expected_intent_books": review_books}),
    }


def _expected_books_s() -> tuple[Any, ...]:
    at_s2, at_s3 = _scenario_s_books()
    return (_books(S1), _books(S2, *at_s2), _books(S3, *at_s3))


def test_portfolio_construction_and_the_risk_manager_receive_the_strategys_intent_book(
    data_root: Path,
) -> None:
    # The strategy, Portfolio construction and the Risk manager each check the book of S1,
    # S2 and S3 against the same hand-derived values; the run succeeds only if all agree.
    books = _expected_books_s()
    tables = run_tables(data_root, **_scenario_s(books, books))
    assert len(tables.allocations) >= 3


@pytest.mark.parametrize("component", ["size", "review"])
def test_a_wrong_expected_intent_book_fails_the_run(data_root: Path, component: str) -> None:
    # Positive control: each checking component does compare. Its S2 expectation holds b
    # only, while the book at S2 holds a (expired) and b.
    _, b_active = _scenario_s_books()[0]
    right = _expected_books_s()
    wrong = (right[0], _books(S2, b_active), right[2])
    size_books, review_books = (wrong, right) if component == "size" else (right, wrong)
    message = run_fails(
        data_root,
        message=f"{component} on 2026-03-04: intent books mismatch",
        **_scenario_s(size_books, review_books),
    )
    assert "expected" in message and "actual" in message


def test_a_checking_component_fails_when_an_expected_session_was_never_checked(
    data_root: Path,
) -> None:
    # Positive control of the guard against a silently skipped expectation: S2 has no
    # `open`, so `size` is not called then; its call at S3 raises.
    books = (_books(S1), _books(S2))
    run_fails(
        data_root,
        constant("BBB", 20.0),
        ((S1, (open_("a", ("BBB", 1.0)),)), (S3, (open_("b", ("BBB", 1.0)),))),
        (),
        "size on 2026-03-05: never called on expected session 2026-03-04",
        portfolio_construction=ComponentConfig(
            BOOK_SIZE, {"gross_notional": "1000", "expected_intent_books": books}
        ),
    )


def test_portfolio_construction_cannot_change_the_intent_books_the_risk_manager_receives(
    data_root: Path,
) -> None:
    # The Risk manager runs after Portfolio construction on the same mapping, which is
    # read-only; a plain dict would let the assignment pass and the run succeed. The fault
    # assigns at S2, the first decision whose book (a, from S1) is not empty.
    run_fails(
        data_root,
        constant("BBB", 20.0),
        ((S1, (open_("a", ("BBB", 1.0)),)), (S2, (open_("b", ("BBB", 1.0)),))),
        (),
        "does not support item assignment",
        portfolio_construction=ComponentConfig(
            "tests.components.misbehaving:MisbehavingPortfolioConstruction",
            {"fault": "mutate_intent_books"},
        ),
    )
