"""Internal crosses and the commission split through Run (#61; ADR 0003, Netting,
Internal crosses, Fills of net orders; ADR 0006, Commission shares).

Every test runs the expectation-checking Scripted strategy with the hand-derived values
in its comments (ADR 0007, Hand-verifiable cases). Fill convention (1, open), zero borrow,
EqualSize and PassThrough unless a test says otherwise. All tickers and prices are
invented.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from tests.components.misrouting_backend import (
    DoubledCrossSettlementBackend,
    DoubledDecisionBackend,
    DroppedCrossSettlementBackend,
    EarlyCrossSettlementBackend,
)
from tests.cost_configs import commission, slippage
from tests.test_intent_book_feedback import (
    MISSING_PRICE,
    S0,
    S1,
    S2,
    S3,
    S6,
    bar,
    book_leg,
    close,
    constant,
    entry,
    equal_size,
    expect,
    expired,
    filled,
    open_,
    record,
    run_fails,
    run_tables,
    update,
)
from windtunnel.kernel import (
    AllocationKind,
    AllocationOutcome,
    AllocationRow,
    CostKind,
    CostLineRow,
    ExpiryReason,
    FillConvention,
    FillRow,
    Instrument,
    LedgerCashRow,
    OrderRow,
    OrderStatus,
    PriceField,
    Session,
)
from windtunnel.run.backend_registry import BACKENDS

AAA, BBB = Instrument("AAA"), Instrument("BBB")
CROSSED, MARKET = AllocationKind.CROSSED, AllocationKind.MARKET
FILLED, EXPIRED = AllocationOutcome.FILLED, AllocationOutcome.EXPIRED
AFTER_END = ExpiryReason.AFTER_END_OF_PERIOD


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path / "data"


def row(
    intent_id: str,
    instrument: Instrument,
    kind: AllocationKind,
    quantity: int,
    order_id: int | None,
    fill_session: Session | None,
    price: str | None,
    share: str = "0.00",
    *,
    session: Session = S1,
    reason: ExpiryReason | None = None,
) -> AllocationRow:
    """One expected `allocations` row; filled unless it has an expiry reason."""
    return AllocationRow(
        "scripted",
        intent_id,
        session,
        instrument,
        kind,
        quantity,
        order_id,
        fill_session,
        FILLED if reason is None else EXPIRED,
        reason,
        None if price is None else Decimal(price),
        Decimal(share),
    )


# --- (a) ADR 0003 required test: opposite intents on one instrument in one decision ----


def test_opposite_intents_on_one_instrument_cross_with_hand_checked_costs(
    data_root: Path,
) -> None:
    # N = 800; AAA close 10 at S1, open 10.00 and close 10.50 at S2; BBB 20, close 21.00
    # at S2. Slippage 10 bps; commission 0.01 per share, minimum 1.00 per order.
    # S1, all opens: x (AAA -1): 800 / 10 = -80. y (AAA 0.75, BBB 0.25): AAA 600 / 10 =
    #   +60, BBB 200 / 20 = +10. z (AAA 0.75, BBB -0.25): AAA +60, BBB -10.
    # BBB cancels completely: crossed +10 / -10, no order.
    # AAA: buys 120, sells 80, so 80 crossed; the buy side pro rata 80 * 60 / 120 = 40
    #   crossed each, 20 market each; one order buys 40.
    # S2: the cross settles at the reference price 10.000000 with no commission; the order
    #   fills at 10.00 * 1.001 = 10.010000; brokerage max(0.40, 1.00) = 1.00, shared
    #   20 / 40: y 0.50, z 0.50.
    # Book at S2, marks AAA 10.50, BBB 21.00:
    #   x: -80 at 10.000000, unrealized (10.50 - 10) * (-80) = -40.00; PnL -40.00.
    #   y: AAA crossed first, then market: (40 * 10 + 20 * 10.01) / 60 = 10.00333... ->
    #     10.003333; unrealized 0.496667 * 60 = 29.80002 -> 29.80; BBB (21 - 20) * 10 =
    #     10.00; PnL 29.80 + 10.00 - 0.50 = 39.30.
    #   z: 29.80 - 10.00 - 0.50 = 19.30.
    # The intents sum to 18.60 = the portfolio's 40 * 10.50 - 400.40 - 1.00.
    aaa = (
        bar("AAA", S0, 10.0, 10.0),
        bar("AAA", S1, 10.0, 10.0),
        bar("AAA", S2, 10.0, 10.5),
    )
    bbb = (bar("BBB", S0, 20.0, 20.0), bar("BBB", S1, 20.0, 20.0), bar("BBB", S2, 20.0, 21.0))
    tables = run_tables(
        data_root,
        aaa + bbb,
        (
            (
                S1,
                (
                    open_("x", ("AAA", -1.0)),
                    open_("y", ("AAA", 0.75), ("BBB", 0.25)),
                    open_("z", ("AAA", 0.75), ("BBB", -0.25)),
                ),
            ),
        ),
        (
            expect(
                S2,
                (
                    record("x", "open", filled("AAA", -80, "10.000000", "0.00", "crossed")),
                    record(
                        "y",
                        "open",
                        filled("AAA", 40, "10.000000", "0.00", "crossed"),
                        filled("AAA", 20, "10.010000", "0.50"),
                        filled("BBB", 10, "20.000000", "0.00", "crossed"),
                    ),
                    record(
                        "z",
                        "open",
                        filled("AAA", 40, "10.000000", "0.00", "crossed"),
                        filled("AAA", 20, "10.010000", "0.50"),
                        filled("BBB", -10, "20.000000", "0.00", "crossed"),
                    ),
                ),
                (
                    entry(
                        "x",
                        "active",
                        1.0,
                        (book_leg("AAA", -1.0, -80, "10.000000", "0.00", "0.00"),),
                        "-40.00",
                    ),
                    entry(
                        "y",
                        "active",
                        1.0,
                        (
                            book_leg("AAA", 0.75, 60, "10.003333", "0.00", "0.50"),
                            book_leg("BBB", 0.25, 10, "20.000000", "0.00", "0.00"),
                        ),
                        "39.30",
                    ),
                    entry(
                        "z",
                        "active",
                        1.0,
                        (
                            book_leg("AAA", 0.75, 60, "10.003333", "0.00", "0.50"),
                            book_leg("BBB", -0.25, -10, "20.000000", "0.00", "0.00"),
                        ),
                        "19.30",
                    ),
                ),
            ),
        ),
        period_end=S2,
        portfolio_construction=equal_size("800"),
        commission=commission(per_share="0.01", min_per_order="1.00", max_pct_of_trade_value="1"),
        slippage=slippage("10"),
    )
    assert tables.allocations == (
        row("x", AAA, CROSSED, -80, None, S2, "10.000000"),
        row("y", AAA, CROSSED, 40, None, S2, "10.000000"),
        row("z", AAA, CROSSED, 40, None, S2, "10.000000"),
        row("y", AAA, MARKET, 20, 1, S2, "10.010000", "0.50"),
        row("z", AAA, MARKET, 20, 1, S2, "10.010000", "0.50"),
        row("y", BBB, CROSSED, 10, None, S2, "20.000000"),
        row("z", BBB, CROSSED, -10, None, S2, "20.000000"),
    )
    assert tables.orders == (
        OrderRow(1, S1, AAA, 40, S2, PriceField.OPEN, OrderStatus.FILLED, None),
    )
    # Portfolio accounting books only the net order's fill, never the crosses.
    assert tables.fills == (FillRow(1, 1, S2, AAA, 40, Decimal("10.000000"), Decimal("10.010000")),)
    assert tables.cost_lines == (CostLineRow(S2, AAA, CostKind.BROKERAGE, 1, Decimal("1.00")),)
    assert tables.ledger_cash[-1] == LedgerCashRow(S2, Decimal("99598.60"))


# --- (b) the cross remainder by largest remainder, ties in processing order ------------


def test_a_cross_remainder_goes_to_the_first_in_processing_order(data_root: Path) -> None:
    # AAA 10 throughout, N = 1000, zero costs.
    # S1: open a (AAA 1): +100, filled at the S2 open.
    # S2, emission order: open s1 (AAA -1) -100, open s2 (AAA -1) -100, open b (AAA 1)
    #   +100, close a -100. Processing order: a (a close comes first), s1, s2, b.
    # Sells 300, buys 100: 100 crossed. On the sell side 100 * 100 / 300 = 33.33 each:
    #   33 each with equal rests, the remaining share to the first in processing order,
    #   a: a -34 crossed, -66 market; s1 and s2 -33 crossed, -67 market; b +100 crossed.
    #   One order sells 200. Everything settles at 10.000000 at S3; all PnL is 0.00.
    # Feedback at S3 in emission order: s1, s2, b, a. a is closed in the book.
    aaa_all = constant("AAA", 10.0)
    tables = run_tables(
        data_root,
        aaa_all,
        (
            (S1, (open_("a", ("AAA", 1.0)),)),
            (
                S2,
                (
                    open_("s1", ("AAA", -1.0)),
                    open_("s2", ("AAA", -1.0)),
                    open_("b", ("AAA", 1.0)),
                    close("a"),
                ),
            ),
        ),
        (
            expect(
                S3,
                (
                    record(
                        "s1",
                        "open",
                        filled("AAA", -33, "10.000000", "0.00", "crossed"),
                        filled("AAA", -67, "10.000000", "0.00"),
                    ),
                    record(
                        "s2",
                        "open",
                        filled("AAA", -33, "10.000000", "0.00", "crossed"),
                        filled("AAA", -67, "10.000000", "0.00"),
                    ),
                    record("b", "open", filled("AAA", 100, "10.000000", "0.00", "crossed")),
                    record(
                        "a",
                        "close",
                        filled("AAA", -34, "10.000000", "0.00", "crossed"),
                        filled("AAA", -66, "10.000000", "0.00"),
                    ),
                ),
                (
                    entry(
                        "a",
                        "closed",
                        None,
                        (book_leg("AAA", None, 0, None, "0.00", "0.00"),),
                        "0.00",
                    ),
                    entry(
                        "s1",
                        "active",
                        1.0,
                        (book_leg("AAA", -1.0, -100, "10.000000", "0.00", "0.00"),),
                        "0.00",
                        opened=S2,
                    ),
                    entry(
                        "s2",
                        "active",
                        1.0,
                        (book_leg("AAA", -1.0, -100, "10.000000", "0.00", "0.00"),),
                        "0.00",
                        opened=S2,
                    ),
                    entry(
                        "b",
                        "active",
                        1.0,
                        (book_leg("AAA", 1.0, 100, "10.000000", "0.00", "0.00"),),
                        "0.00",
                        opened=S2,
                    ),
                ),
            ),
        ),
        period_end=S3,
    )
    assert tables.orders[-1] == OrderRow(
        2, S2, AAA, -200, S3, PriceField.OPEN, OrderStatus.FILLED, None
    )


# --- (c) the commission split per line by largest remainder --------------------------


def test_each_commission_line_is_split_by_largest_remainder(data_root: Path) -> None:
    # AAA 10, BBB 10 throughout; N = 40; brokerage 0.0325 per share, CAT 0.035 per share,
    # zero slippage.
    # S1, opens in emission and processing order: a (AAA 0.75, BBB 0.25): AAA
    #   40 * 0.75 / 10 = 3, BBB 1; b (AAA 0.25, BBB 0.75): AAA 1, BBB 3.
    # Two orders, AAA +4 (a 3, b 1) and BBB +4 (a 1, b 3), each with brokerage
    #   0.0325 * 4 = 0.13 and CAT 0.035 * 4 = 0.14; weights 4.
    # AAA: brokerage 13 cents: a 39 / 4 -> 9 rest 3, b 13 / 4 -> 3 rest 1, the remaining
    #   cent to a: 10 / 3. CAT 14 cents: a 10 rest 2, b 3 rest 2, the tie to a: 11 / 3.
    #   a 0.21, b 0.06.
    # BBB: brokerage: a 3 rest 1, b 9 rest 3, the cent to b: 3 / 10. CAT: a 3 rest 2,
    #   b 10 rest 2, the tie to a: 4 / 10. a 0.07, b 0.20.
    # Per intent a 0.28, b 0.26; together 0.54 = the four commission lines.
    # Separates: the sum split (27 cents) gives AAA 0.20 / 0.07; half-even with the last
    # taking the difference gives AAA 0.20 / 0.07; the remainder in processing order
    # ignoring the fractional parts gives BBB 0.08 / 0.19; the tie to the last gives AAA
    # 0.20 / 0.07 and BBB 0.06 / 0.21.
    tables = run_tables(
        data_root,
        constant("AAA", 10.0)[:3] + constant("BBB", 10.0)[:3],
        (
            (
                S1,
                (
                    open_("a", ("AAA", 0.75), ("BBB", 0.25)),
                    open_("b", ("AAA", 0.25), ("BBB", 0.75)),
                ),
            ),
        ),
        (
            expect(
                S2,
                (
                    record(
                        "a",
                        "open",
                        filled("AAA", 3, "10.000000", "0.21"),
                        filled("BBB", 1, "10.000000", "0.07"),
                    ),
                    record(
                        "b",
                        "open",
                        filled("AAA", 1, "10.000000", "0.06"),
                        filled("BBB", 3, "10.000000", "0.20"),
                    ),
                ),
                (
                    entry(
                        "a",
                        "active",
                        1.0,
                        (
                            book_leg("AAA", 0.75, 3, "10.000000", "0.00", "0.21"),
                            book_leg("BBB", 0.25, 1, "10.000000", "0.00", "0.07"),
                        ),
                        "-0.28",
                    ),
                    entry(
                        "b",
                        "active",
                        1.0,
                        (
                            book_leg("AAA", 0.25, 1, "10.000000", "0.00", "0.06"),
                            book_leg("BBB", 0.75, 3, "10.000000", "0.00", "0.20"),
                        ),
                        "-0.26",
                    ),
                ),
            ),
        ),
        period_end=S2,
        portfolio_construction=equal_size("40"),
        commission=commission(
            per_share="0.0325", max_pct_of_trade_value="1", cat_rate_per_share="0.035"
        ),
    )
    assert [r.commission_share for r in tables.allocations] == [
        Decimal(s) for s in ("0.21", "0.06", "0.07", "0.20")
    ]
    assert sum(c.amount for c in tables.cost_lines) == Decimal("0.54")


# --- (d) a leg flips across its crossed and market allocation --------------------------


def test_a_flip_across_crossed_and_market_replays_the_cross_first(data_root: Path) -> None:
    # AAA 10 / 10 through S2, S3 open 12.00 and close 12.00; N = 1000, slippage 50 bps,
    # zero commission.
    # S1: open a (AAA 1): +100, filled at the S2 open at 10 * 1.005 = 10.050000.
    # S2: update a (AAA -1): target -100, allocation -200 (non-reducing, passed); open b
    #   (AAA 1): +100. a crossed -100 and market -100; b crossed +100; one order sells 100.
    # S3: the cross settles at 12.000000, the order fills at 12 * 0.995 = 11.940000.
    # Crossed first (decision order, D9): realized (10.05 - 12) * (-100) = 195.00, then
    #   -100 opens at 11.940000; unrealized (12 - 11.94) * (-100) = -6.00; PnL 189.00.
    #   Market first would give realized 189.00 and average 12.000000, the same PnL.
    # b: +100 at 12.000000, PnL 0.00. The portfolio: -1005.00 + 1194.00 = 189.00.
    aaa = (
        bar("AAA", S0, 10.0, 10.0),
        bar("AAA", S1, 10.0, 10.0),
        bar("AAA", S2, 10.0, 10.0),
        bar("AAA", S3, 12.0, 12.0),
    )
    run_tables(
        data_root,
        aaa,
        (
            (S1, (open_("a", ("AAA", 1.0)),)),
            (S2, (update("a", ("AAA", -1.0)), open_("b", ("AAA", 1.0)))),
        ),
        (
            expect(
                S3,
                (
                    record(
                        "a",
                        "update",
                        filled("AAA", -100, "12.000000", "0.00", "crossed"),
                        filled("AAA", -100, "11.940000", "0.00"),
                    ),
                    record("b", "open", filled("AAA", 100, "12.000000", "0.00", "crossed")),
                ),
                (
                    entry(
                        "a",
                        "active",
                        1.0,
                        (book_leg("AAA", -1.0, -100, "11.940000", "195.00", "0.00"),),
                        "189.00",
                    ),
                    entry(
                        "b",
                        "active",
                        1.0,
                        (book_leg("AAA", 1.0, 100, "12.000000", "0.00", "0.00"),),
                        "0.00",
                        opened=S2,
                    ),
                ),
            ),
        ),
        period_end=S3,
        slippage=slippage("50"),
    )


# --- (e1) a missing reference price expires the crossed allocations --------------------


def test_a_cross_without_a_reference_price_expires(data_root: Path) -> None:
    # AAA 10, no AAA bar at S2; N = 1000. S1: open x (AAA -1) -100 and open y (AAA 1)
    # +100 cancel completely: crossed -100 / +100, no order. At S2 the reference price is
    # missing: both expire with "missing price", fill session S2. Both intents are
    # expired: all their allocations expired (D11).
    tables = run_tables(
        data_root,
        constant("AAA", 10.0, missing=(S2,))[:3],
        ((S1, (open_("x", ("AAA", -1.0)), open_("y", ("AAA", 1.0)))),),
        (
            expect(
                S2,
                (
                    record("x", "open", expired("AAA", -100, MISSING_PRICE, "crossed")),
                    record("y", "open", expired("AAA", 100, MISSING_PRICE, "crossed")),
                ),
                (
                    entry(
                        "x",
                        "expired",
                        1.0,
                        (book_leg("AAA", -1.0, 0, None, "0.00", "0.00"),),
                        "0.00",
                    ),
                    entry(
                        "y",
                        "expired",
                        1.0,
                        (book_leg("AAA", 1.0, 0, None, "0.00", "0.00"),),
                        "0.00",
                    ),
                ),
            ),
        ),
        period_end=S3,
    )
    missing = ExpiryReason.MISSING_PRICE
    assert tables.allocations == (
        row("x", AAA, CROSSED, -100, None, S2, None, reason=missing),
        row("y", AAA, CROSSED, 100, None, S2, None, reason=missing),
    )
    assert tables.orders == ()
    assert tables.fills == ()


# --- (e2) a fill slot after the period end expires crossed and market allocations ------


def test_crosses_whose_fill_slot_lies_after_the_period_end_expire(data_root: Path) -> None:
    # AAA 10, BBB 20; N = 1000. On the period end S6: open p (AAA -1) -100; open q
    # (AAA 1, BBB 1): AAA 500 / 10 = +50, BBB 500 / 20 = +25. AAA: p crossed -50, market
    # -50; q crossed +50; BBB: order +25. The fill slot lies after the period end: in
    # the final step all four expire "after end of period" with no fill session.
    tables = run_tables(
        data_root,
        constant("AAA", 10.0) + constant("BBB", 20.0),
        ((S6, (open_("p", ("AAA", -1.0)), open_("q", ("AAA", 1.0), ("BBB", 1.0)))),),
        (),
    )
    assert tables.allocations == (
        row("p", AAA, CROSSED, -50, None, None, None, session=S6, reason=AFTER_END),
        row("q", AAA, CROSSED, 50, None, None, None, session=S6, reason=AFTER_END),
        row("p", AAA, MARKET, -50, 1, None, None, session=S6, reason=AFTER_END),
        row("q", BBB, MARKET, 25, 2, None, None, session=S6, reason=AFTER_END),
    )


# --- (f) under (0, close) a cross settles in step 1 of the next session ----------------


def test_under_zero_close_a_cross_settles_at_the_close_of_its_decision(
    data_root: Path,
) -> None:
    # AAA open 9, close 10 throughout; N = 1000. S1: open x (AAA -1) -100, open y (AAA 1)
    # +100, crossed completely. Under (0, close) the fill slot is the close of S1; the
    # cross settles in step 1 of S2 at the reference price 10.000000, fill session S1.
    aaa = tuple(bar("AAA", s, 9.0, 10.0) for s in (S0, S1, S2))
    tables = run_tables(
        data_root,
        aaa,
        ((S1, (open_("x", ("AAA", -1.0)), open_("y", ("AAA", 1.0)))),),
        (
            expect(
                S2,
                (
                    record("x", "open", filled("AAA", -100, "10.000000", "0.00", "crossed")),
                    record("y", "open", filled("AAA", 100, "10.000000", "0.00", "crossed")),
                ),
                (
                    entry(
                        "x",
                        "active",
                        1.0,
                        (book_leg("AAA", -1.0, -100, "10.000000", "0.00", "0.00"),),
                        "0.00",
                    ),
                    entry(
                        "y",
                        "active",
                        1.0,
                        (book_leg("AAA", 1.0, 100, "10.000000", "0.00", "0.00"),),
                        "0.00",
                    ),
                ),
            ),
        ),
        period_end=S2,
        fill_convention=FillConvention(0, PriceField.CLOSE),
    )
    assert tables.allocations == (
        row("x", AAA, CROSSED, -100, None, S1, "10.000000"),
        row("y", AAA, CROSSED, 100, None, S1, "10.000000"),
    )


def test_a_cross_settles_at_the_reference_price_of_its_own_instrument(
    data_root: Path,
) -> None:
    # AAA 10.0 and BBB 20.0 throughout; N = 1000. S1: open x (AAA -1), open y (AAA 1):
    # 1000 / 10 = 100 each, crossed completely, so no order and BBB stays untraded. The
    # fill slot is the open of S2: both cross rows settle at AAA's 10.000000, never at
    # BBB's 20.000000 (#118).
    tables = run_tables(
        data_root,
        constant("AAA", 10.0) + constant("BBB", 20.0),
        ((S1, (open_("x", ("AAA", -1.0)), open_("y", ("AAA", 1.0)))),),
        (),
        period_end=S2,
    )
    assert tables.allocations == (
        row("x", AAA, CROSSED, -100, None, S2, "10.000000"),
        row("y", AAA, CROSSED, 100, None, S2, "10.000000"),
    )


# --- guards -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("backend", "message"),
    [
        (DroppedCrossSettlementBackend, "unsettled crossed allocations on AAA"),
        (DoubledCrossSettlementBackend, "already settled"),
    ],
)
def test_a_misrouted_cross_settlement_fails_the_run(
    data_root: Path, monkeypatch: pytest.MonkeyPatch, backend: type, message: str
) -> None:
    # D1 on #61: crosses the Engine never settles must not pass silently; a second
    # settlement of one decision fails at once.
    monkeypatch.setitem(BACKENDS, "misrouting", backend)
    run_fails(
        data_root,
        constant("AAA", 10.0),
        ((S1, (open_("x", ("AAA", -1.0)), open_("y", ("AAA", 1.0)))),),
        (),
        message,
        backend="misrouting",
    )


def test_a_cross_recorded_after_its_decision_settled_fails_the_run(
    data_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # #118: a decision's crosses are recorded before they settle. A backend that settles
    # them ahead of the decision breaks that order; the run fails at the recording, not
    # later at a second settlement.
    monkeypatch.setitem(BACKENDS, "misrouting", EarlyCrossSettlementBackend)
    run_fails(
        data_root,
        constant("AAA", 10.0),
        ((S1, (open_("x", ("AAA", -1.0)), open_("y", ("AAA", 1.0)))),),
        (),
        "recorded after the crosses of",
        backend="misrouting",
    )


def test_a_second_record_of_an_intent_in_one_session_fails_the_run(
    data_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # #118: an intent's records come in strictly increasing sessions. A backend that
    # decides S2 twice records the update of x twice in S2. The same weight and strength
    # give the same target, so no allocation is left unsettled in the second call's
    # intent book.
    monkeypatch.setitem(BACKENDS, "misrouting", DoubledDecisionBackend)
    run_fails(
        data_root,
        constant("AAA", 10.0),
        ((S1, (open_("x", ("AAA", 1.0)),)), (S2, (update("x", ("AAA", 1.0)),))),
        (),
        r"record of .* after one on",
        backend="misrouting",
    )
