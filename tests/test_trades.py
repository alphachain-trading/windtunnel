"""The trade list through Run: `trades` v1 (#188; ADR 0006, Trade list, Attribution of
borrow and dividends, Reconciliation).

All tickers and prices are invented.
"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Final

import pytest

from tests.cost_configs import borrow, commission, slippage
from tests.synthetic_snapshots import build_snapshot
from tests.test_intent_book_feedback import (
    S1,
    S2,
    S4,
    S6,
    SESSIONS,
    bar,
    close,
    equal_size,
    make_config,
    open_,
)
from tests.test_persistence import RESULT as PERSISTED_RESULT
from tests.test_persistence import TABLES as PERSISTED_TABLES
from windtunnel.analysis import AnalysisError, TradeRow, analyse_run, read_trades
from windtunnel.kernel import (
    AllocationKind,
    AllocationOutcome,
    AllocationRow,
    CostKind,
    CostLineRow,
    DividendLineRow,
    FillRow,
    Instrument,
    LedgerCashRow,
    LedgerPositionRow,
    OrderRow,
    OrderStatus,
    PriceField,
    Session,
)
from windtunnel.persistence import write_run_result
from windtunnel.run import run
from windtunnel.snapshot.request import Dividend

AAA, BBB = Instrument("AAA"), Instrument("BBB")
S5 = SESSIONS[5]


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path / "data"


def trade(
    intent: str,
    entry: str,
    exit_: str | None,
    holding: int,
    gross: str,
    fee: str,
    dividends: str,
    borrowed: str,
    pnl: str,
    return_: str,
) -> TradeRow:
    return TradeRow(
        strategy_id="scripted",
        intent_id=intent,
        entry_session=Session(date.fromisoformat(entry)),
        exit_session=None if exit_ is None else Session(date.fromisoformat(exit_)),
        open=exit_ is None,
        holding_sessions=holding,
        gross_notional_at_entry=Decimal(gross),
        commission=Decimal(fee),
        dividends=Decimal(dividends),
        borrow=Decimal(borrowed),
        pnl=Decimal(pnl),
        return_=Decimal(return_),
    )


def test_the_trade_list_is_hand_checked_on_crosses_borrow_dividends_and_a_net_zero_end(
    data_root: Path,
) -> None:
    # EqualSize 1000, slippage 10 bps, brokerage 0.01 per share, borrow 3.65 % ACT/365
    # (0.0001 of the short value per calendar day), fill convention (1, open). AAA closes
    # at 10.00 and opens at 10.00 except the open of S2 (10.01) and the close of S6
    # (10.50); BBB at 20.00 except the open of S5 (21.00). Dividends on AAA: 0.20 at S4,
    # 0.10 at S6. The period is S1 (03-03) .. S6 (03-10).
    # S1: x AAA 0.5, BBB 0.5 -> AAA +50, BBB +25; y AAA -1 -> -100. AAA: x +50 crosses y's
    #   -50 at the S2 open 10.010000; y sells 50 at 10.01 * 0.999 = 9.999990 (brokerage
    #   0.50); x buys 25 BBB at 20.020000 (0.25). Net AAA -50 from S2 (03-04).
    # Borrow on the net short -50 at 10.00: S3 0.05 (1 day), S4 0.05, S5 0.15 (Fri ->
    #   Mon, 3 days); all of it to y, the only short intent, although x's long offsets half
    #   (the convention of ADR 0006).
    # S4 dividend 0.20 on the S3 holdings: line -50 * 0.20 = -10.00; x +50 * 0.20 = 10.00,
    #   y -100 * 0.20 = -20.00.
    # S4: close x, open v AAA 1 -> +100. AAA: x's -50 crosses v's +50 at 10.000000; v buys
    #   50 at 10.010000 (0.50); x sells 25 BBB at 21 * 0.999 = 20.979000 (0.25). From S5
    #   (03-09) AAA nets to zero (y -100, v +100): no ledger row, so Run passes the marks.
    # S6 dividend 0.10 on the S5 holdings: no line (net zero), split with a total of zero:
    #   y -10.00, v +10.00.
    # x: trading -500.50 - 500.50 + 500.00 + 524.475 = 23.475; - 0.50 + 10.00 = 32.975;
    #   gross at entry 500.50 + 500.50 = 1001.00; return 32.975 / 1001 = 0.032942057942.
    # y: 500.50 + 499.9995 - 100 * 10.50 = -49.5005; - 0.50 - 30.00 - 0.25 = -80.2505;
    #   gross 500.50 + 499.9995; open, valued at the S6 close 10.50.
    # v: -500.00 - 500.50 + 100 * 10.50 = 49.50; - 0.50 + 10.00 = 59.00; gross 1000.50.
    # Reconciliation: 32.975 - 80.2505 + 59.00 = 11.7245 = total net PnL 11.73 + the fills'
    #   rounding (-500.00 + 499.9995) + (-524.48 + 524.475) = -0.0055.
    # Wrong variants and what they change: borrow split over all holders by |q| -> x 0.09,
    #   y 0.16; borrow by signed q over all holders -> x -0.05 at S3; dividend split by |q|
    #   as a pro rata of the line -> x -3.33, y -6.67 at S4; holdings counted up to the
    #   line's own session -> no change here, caught by the tie test below; no dividend
    #   without a line -> y -20.00, v 0.00, the reconciliation still holds; trading PnL
    #   rounded to cents -> x 32.98; entry counted in holding sessions -> x 4; gross over
    #   all fills -> x 2025.475; unmarked open leg valued at 0 -> y and v off by 1050.
    aaa = tuple(
        bar("AAA", s, 10.01 if s == S2 else 10.0, 10.5 if s == S6 else 10.0) for s in SESSIONS
    )
    bbb = tuple(bar("BBB", s, 21.0 if s == S5 else 20.0, 20.0) for s in SESSIONS)
    snapshot_id = build_snapshot(
        data_root / "snapshots",
        SESSIONS,
        aaa + bbb,
        (Dividend(AAA, S4, 0.20), Dividend(AAA, S6, 0.10)),
    )
    config = make_config(
        snapshot_id,
        (AAA, BBB),
        (
            (S1, (open_("x", ("AAA", 0.5), ("BBB", 0.5)), open_("y", ("AAA", -1.0)))),
            (S4, (close("x"), open_("v", ("AAA", 1.0)))),
        ),
        (),
        portfolio_construction=equal_size("1000"),
        commission=commission(per_share="0.01", max_pct_of_trade_value="1"),
        slippage=slippage("10"),
        borrow=borrow("0.0365", "ACT/365"),
    )

    completed = run(config, data_root=data_root)

    assert read_trades(completed.run_dir) == (
        trade(
            "v", "2026-03-09", None, 1, "1000.5", "0.50", "10.00", "0.00", "59", "0.058970514743"
        ),
        trade(
            "x",
            "2026-03-04",
            "2026-03-09",
            3,
            "1001",
            "0.50",
            "10.00",
            "0.00",
            "32.975",
            "0.032942057942",
        ),
        trade(
            "y",
            "2026-03-04",
            None,
            4,
            "1000.4995",
            "0.50",
            "-30.00",
            "0.25",
            "-80.2505",
            "-0.080210434888",
        ),
    )
    assert completed.performance_metrics.total_net_pnl == Decimal("11.73")


# --- attribution and guards on a run result written directly ---------------------------

D1, D2, D3 = (Session(date(2026, 3, day)) for day in (2, 3, 4))


def two_shorts_run(tmp_path: Path, last_cash: str = "1097.95") -> Path:
    """a and b each sell 10 AAA at 10.000000 (one order, no commission), decided at d1 and
    filled at d2; b buys its 10 back at 10.000000, decided at d2 and filled at d3. d3 books
    borrow 0.05 and a dividend of 0.100000 (-2.00) on the d2 short of 20, before b's
    buy-back counts. Initial capital 1000.00: d3 cash 1200.00 - 0.05 - 2.00 - 100.00 =
    1097.95, total net PnL 1097.95 - 10 * 10 - 1000.00 = -2.05."""

    def allocation(intent: str, session: Session, quantity: int, order_id: int) -> AllocationRow:
        return AllocationRow(
            "s",
            intent,
            session,
            AAA,
            AllocationKind.MARKET,
            quantity,
            order_id,
            D2 if session == D1 else D3,
            AllocationOutcome.FILLED,
            None,
            Decimal("10.000000"),
            Decimal("0.00"),
        )

    tables = replace(
        PERSISTED_TABLES,
        ledger_cash=(
            LedgerCashRow(D1, Decimal("1000.00")),
            LedgerCashRow(D2, Decimal("1200.00")),
            LedgerCashRow(D3, Decimal(last_cash)),
        ),
        ledger_positions=(
            LedgerPositionRow(D2, AAA, -20, Decimal("10.000000"), False),
            LedgerPositionRow(D3, AAA, -10, Decimal("10.000000"), False),
        ),
        cost_lines=(CostLineRow(D3, AAA, CostKind.BORROW, None, Decimal("0.05")),),
        dividend_lines=(DividendLineRow(D3, AAA, -20, Decimal("0.100000"), Decimal("-2.00")),),
        orders=(
            OrderRow(1, D1, AAA, -20, D2, PriceField.OPEN, OrderStatus.FILLED, None),
            OrderRow(2, D2, AAA, 10, D3, PriceField.OPEN, OrderStatus.FILLED, None),
        ),
        fills=(
            FillRow(1, 1, D2, AAA, -20, Decimal("10.000000"), Decimal("10.000000")),
            FillRow(2, 2, D3, AAA, 10, Decimal("10.000000"), Decimal("10.000000")),
        ),
        allocations=(
            allocation("a", D1, -10, 1),
            allocation("b", D1, -10, 1),
            allocation("b", D2, 10, 2),
        ),
    )
    stored = write_run_result(tmp_path / "runs", replace(PERSISTED_RESULT, tables=tables))
    return stored.run_dir


MARKS: Final = {AAA: Decimal("10.000000")}
DIVIDENDS: Final = {(D3, AAA): Decimal("0.100000")}


def test_a_tie_in_the_borrow_split_goes_to_the_first_intent_in_key_order(
    tmp_path: Path,
) -> None:
    # 0.05 over two shorts of 10 each: 0.025 each, rounded down 0.02 and 0.02; the one
    # remaining cent goes to a (equal fractional parts, key order). The dividend: -1.00
    # each. Wrong variants: ties in reverse order -> a 0.02, b 0.03; holdings counted up
    # to d3, the line's own session, so b's buy-back counts -> a 0.05 and -2.00, b none.
    run_dir = two_shorts_run(tmp_path)

    analyse_run(run_dir, MARKS, DIVIDENDS)

    assert [(r.intent_id, r.borrow, r.dividends, r.pnl) for r in read_trades(run_dir)] == [
        ("a", Decimal("0.03"), Decimal("-1.00"), Decimal("-1.030000")),
        ("b", Decimal("0.02"), Decimal("-1.00"), Decimal("-1.020000")),
    ]


def test_trades_that_do_not_reconcile_fail_the_analysis(tmp_path: Path) -> None:
    # One cent more cash than the bookings explain: total net PnL -2.04, trades -2.05.
    run_dir = two_shorts_run(tmp_path, last_cash="1097.96")

    with pytest.raises(AnalysisError, match="does not reconcile with the total net PnL"):
        analyse_run(run_dir, MARKS, DIVIDENDS)


def test_a_passed_mark_that_differs_from_the_ledger_fails_the_analysis(tmp_path: Path) -> None:
    run_dir = two_shorts_run(tmp_path)

    with pytest.raises(
        AnalysisError, match=re.escape("the mark of AAA at 2026-03-04 is 10.000000 in the ledger")
    ):
        analyse_run(run_dir, {AAA: Decimal("10.010000")}, DIVIDENDS)


def test_a_passed_dividend_that_differs_from_the_dividend_line_fails_the_analysis(
    tmp_path: Path,
) -> None:
    run_dir = two_shorts_run(tmp_path)

    with pytest.raises(
        AnalysisError,
        match=re.escape(
            "the dividend line of AAA at 2026-03-04 has cash per share 0.100000, the passed "
            "dividend 0.200000"
        ),
    ):
        analyse_run(run_dir, MARKS, {(D3, AAA): Decimal("0.200000")})
