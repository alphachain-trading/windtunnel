"""`equity_curve` v1 through Run (#176; ADR 0006, Artifacts, Equity curve).

Every run uses the Scripted strategy, fill convention (0, close), EqualSize, PassThrough,
zero borrow and slippage; commission is 0.01 or 0.03 per share or zero. Each test asserts
the ledger rows its expected values rest on. A return is derived as Fraction -> n
(round half to even of the Fraction times 10**12) -> Decimal(n E-12). All tickers and
prices are invented.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tests.cost_configs import commission
from tests.synthetic_snapshots import build_snapshot
from tests.test_intent_book_feedback import S1, S2, S3, S4, S5, S6, SESSIONS, bar, close
from tests.test_walking_skeleton import make_config, open_intent
from windtunnel.analysis import EquityCurveRow, read_equity_curve
from windtunnel.kernel import (
    ComponentConfig,
    FillConvention,
    InitialCapital,
    Instrument,
    LedgerCashRow,
    LedgerPositionRow,
    PriceField,
    ResultTables,
    RunOutcome,
    Session,
)
from windtunnel.persistence import read_run_result
from windtunnel.run import run

AAA, BBB = Instrument("AAA"), Instrument("BBB")


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path / "data"


def run_curve(
    data_root: Path,
    closes: dict[str, tuple[float | None, ...]],
    schedule: tuple[Any, ...],
    *,
    capital: str,
    gross_notional: str,
    per_share: str,
    period_end: Session,
) -> tuple[ResultTables, tuple[EquityCurveRow, ...]]:
    """Run `schedule` on bars with open = close per session S0..S6 and return the stored
    tables and the equity curve read back through the public reader."""
    bars = tuple(
        bar(name, session, price, price)
        for name, path in closes.items()
        for session, price in zip(SESSIONS, path, strict=True)
    )
    snapshot_id = build_snapshot(data_root / "snapshots", SESSIONS, bars)
    config = make_config(
        snapshot_id,
        schedule,
        instruments=tuple(Instrument(name) for name in closes),
        period_end=period_end,
        fill_convention=FillConvention(0, PriceField.CLOSE),
        initial_capital=InitialCapital(Decimal(capital), "USD"),
        portfolio_construction=ComponentConfig(
            "windtunnel.components.portfolio_construction:EqualSize",
            {"gross_notional": gross_notional},
        ),
        commission=commission(per_share=per_share, max_pct_of_trade_value="1"),
    )
    completed = run(config, data_root=data_root)
    assert completed.outcome is RunOutcome.NEW
    return read_run_result(completed.run_dir).tables, read_equity_curve(completed.run_dir)


def row(session: Session, equity: str, daily_return: str | None) -> EquityCurveRow:
    return EquityCurveRow(
        session, Decimal(equity), None if daily_return is None else Decimal(daily_return)
    )


def cash(*rows: tuple[Session, str]) -> tuple[LedgerCashRow, ...]:
    return tuple(LedgerCashRow(s, Decimal(c)) for s, c in rows)


# --- a long trade with a stale mark and flat sessions around it ------------------------


def long_trade(data_root: Path) -> tuple[ResultTables, tuple[EquityCurveRow, ...]]:
    """Capital 100000.00, N = 1000, 0.01 per share. AAA closes 10.00 (S0-S2), 10.20, none
    at S4 (stale mark), 10.50 (S5, S6). Open long AAA at S2: 1000 / 10.00 = 100 shares at
    close S2; close it at S5 at close S5. S1 and S6 are flat."""
    tables, curve = run_curve(
        data_root,
        {"AAA": (10.0, 10.0, 10.0, 10.2, None, 10.5, 10.5)},
        (
            {"session": S2, "intents": (open_intent("long", "AAA", 1.0),)},
            {"session": S5, "intents": (close("long"),)},
        ),
        capital="100000.00",
        gross_notional="1000",
        per_share="0.01",
        period_end=S6,
    )
    # S2: 100000.00 - 100 * 10.00 - 1.00; S5: 98999.00 + 100 * 10.50 - 1.00.
    assert tables.ledger_cash == cash(
        (S1, "100000.00"),
        (S2, "98999.00"),
        (S3, "98999.00"),
        (S4, "98999.00"),
        (S5, "100048.00"),
        (S6, "100048.00"),
    )
    assert tables.ledger_positions == (
        LedgerPositionRow(S2, AAA, 100, Decimal("10.000000"), False),
        LedgerPositionRow(S3, AAA, 100, Decimal("10.200000"), False),
        LedgerPositionRow(S4, AAA, 100, Decimal("10.200000"), True),
    )
    return tables, curve


# Equity: S2 98999.00 + 1000.00; S3 98999.00 + 1020.00; S4 the same at the stale mark.
# S2: -1/100000 -> n = -10000000; S3: 20/99999 = 0.000200002000020... -> n = 200002000;
# S5: 29/100019 = 0.000289944910467... -> n = 289944910.
LONG_TRADE_CURVE = (
    row(S1, "100000.00", "0E-12"),
    row(S2, "99999.00", "-0.000010000000"),
    row(S3, "100019.00", "0.000200002000"),
    row(S4, "100019.00", "0E-12"),
    row(S5, "100048.00", "0.000289944910"),
    row(S6, "100048.00", "0E-12"),
)


def test_a_held_position_counts_at_its_mark_against_the_previous_session(
    data_root: Path,
) -> None:
    _, curve = long_trade(data_root)
    # S3 holds 100 AAA: cash only would give 98999/98999 - 1 = 0, a return against the
    # initial capital 100019/100000 - 1 = 0.000190000000.
    assert curve[2] == row(S3, "100019.00", "0.000200002000")


def test_a_stale_mark_counts_in_the_equity(data_root: Path) -> None:
    _, curve = long_trade(data_root)
    # Without the stale row S4 would be 98999.00, with the return -0.010198062368.
    assert curve[3] == row(S4, "100019.00", "0E-12")


def test_every_session_of_ledger_cash_has_a_row(data_root: Path) -> None:
    tables, curve = long_trade(data_root)
    # ledger_positions has rows only for S2 to S4; S1 and S6 are flat.
    assert {r.session for r in tables.ledger_positions} == {S2, S3, S4}
    assert curve == LONG_TRADE_CURVE


def test_the_reader_returns_decimals(data_root: Path) -> None:
    _, curve = long_trade(data_root)
    assert curve == LONG_TRADE_CURVE
    # 99999.0 == Decimal("99999.00") holds for a float too, so the type is checked.
    assert all(type(r.equity) is Decimal and type(r.daily_return) is Decimal for r in curve)


# --- the first session and the rounding midpoints ---------------------------------------


def one_share(data_root: Path, per_share: str) -> tuple[EquityCurveRow, ...]:
    """Capital 20000000000.00, N = 10, AAA at 10.00 throughout: one share bought at close
    S1, so the first session's equity is the capital minus the commission."""
    tables, curve = run_curve(
        data_root,
        {"AAA": (10.0,) * len(SESSIONS)},
        ({"session": S1, "intents": (open_intent("long", "AAA", 1.0),)},),
        capital="20000000000.00",
        gross_notional="10",
        per_share=per_share,
        period_end=S2,
    )
    after = Decimal("20000000000.00") - Decimal("10.00") - Decimal(per_share)
    assert tables.ledger_cash == (LedgerCashRow(S1, after), LedgerCashRow(S2, after))
    assert tables.ledger_positions == (
        LedgerPositionRow(S1, AAA, 1, Decimal("10.000000"), False),
        LedgerPositionRow(S2, AAA, 1, Decimal("10.000000"), False),
    )
    return curve


def test_the_first_session_is_measured_against_the_initial_capital(data_root: Path) -> None:
    curve = one_share(data_root, "0.03")
    # -0.03 / 20000000000 = -3/2 * 10**-12 -> n = -2. Dropped, 0, null or measured
    # against itself (0) all differ.
    assert curve == (
        row(S1, "19999999999.97", "-0.000000000002"),
        row(S2, "19999999999.97", "0E-12"),
    )


@pytest.mark.parametrize(
    ("per_share", "equity", "expected"),
    [
        # -1/2 * 10**-12 -> n = 0 (to even); half up gives -1E-12.
        ("0.01", "19999999999.99", "0E-12"),
        # -3/2 * 10**-12 -> n = -2 (to even); round down and float division give -1E-12.
        ("0.03", "19999999999.97", "-0.000000000002"),
    ],
    ids=["down-to-even", "up-to-even"],
)
def test_a_return_on_a_midpoint_rounds_half_to_even(
    data_root: Path, per_share: str, equity: str, expected: str
) -> None:
    assert one_share(data_root, per_share)[0] == row(S1, equity, expected)


# --- ruin -------------------------------------------------------------------------------


def test_equity_at_or_below_zero_gives_a_null_return_in_the_next_session(
    data_root: Path,
) -> None:
    # Capital 1000.00, N = 1000, no costs: short 100 BBB at close S1 10.00; BBB closes 25,
    # 15, 20, 12, 12. Equity 2000.00 - 100 * close.
    tables, curve = run_curve(
        data_root,
        {"BBB": (10.0, 10.0, 25.0, 15.0, 20.0, 12.0, 12.0)},
        ({"session": S1, "intents": (open_intent("short", "BBB", -1.0),)},),
        capital="1000.00",
        gross_notional="1000",
        per_share="0",
        period_end=S6,
    )
    sessions = (S1, S2, S3, S4, S5, S6)
    assert tables.ledger_cash == cash(*((s, "2000.00") for s in sessions))
    marks = ("10.000000", "25.000000", "15.000000", "20.000000", "12.000000", "12.000000")
    assert tables.ledger_positions == tuple(
        LedgerPositionRow(s, BBB, -100, Decimal(m), False)
        for s, m in zip(sessions, marks, strict=True)
    )
    # S3 follows -500.00 and S5 follows 0.00: null. S4 and S6 follow a positive equity.
    assert curve == (
        row(S1, "1000.00", "0E-12"),
        row(S2, "-500.00", "-1.500000000000"),
        row(S3, "500.00", None),
        row(S4, "0.00", "-1.000000000000"),
        row(S5, "800.00", None),
        row(S6, "800.00", "0E-12"),
    )


# --- a return beyond the decimal context's precision -----------------------------------


def test_a_return_beyond_28_digits_is_exact(data_root: Path) -> None:
    # Capital 10.00, N = 10, no costs: one share bought at close S1 10.00; AAA falls to
    # 0.000007 at S2 and jumps to 123456789012 at S3.
    tables, curve = run_curve(
        data_root,
        {"AAA": (10.0, 10.0, 0.000007, 123456789012.0, 1.0, 1.0, 1.0)},
        ({"session": S1, "intents": (open_intent("long", "AAA", 1.0),)},),
        capital="10.00",
        gross_notional="10",
        per_share="0",
        period_end=S3,
    )
    assert tables.ledger_cash == cash((S1, "0.00"), (S2, "0.00"), (S3, "0.00"))
    assert tables.ledger_positions == (
        LedgerPositionRow(S1, AAA, 1, Decimal("10.000000"), False),
        LedgerPositionRow(S2, AAA, 1, Decimal("0.000007"), False),
        LedgerPositionRow(S3, AAA, 1, Decimal("123456789012.000000"), False),
    )
    # S2: 0.000007 / 10 - 1 -> n = -999999300000. S3: 123456789012 * 10**6 / 7 - 1 =
    # 17636684144571427.571428571428571... (29 digits at scale 12) -> n ends in ...429;
    # Decimal.scaleb gives ...57142857143, round down ...428, float ...427.000000000000,
    # and a Decimal division in the context raises InvalidOperation.
    assert curve == (
        row(S1, "10.00", "0E-12"),
        row(S2, "0.000007", "-0.999999300000"),
        row(S3, "123456789012.000000", "17636684144571427.571428571429"),
    )
