"""Cost components through Run (#57; ADR 0007; ADR 0001, Mark price and borrow).

The known-answer run with all three cost components non-zero, borrow over a weekend up
to `period_end`, the borrow basis of decision 2 on #57, zero amounts not booked
(decision 4) and the slippage guard. EqualSize (N = 1000), PassThrough, the Scripted
strategy. All values are invented; every expected value is derived by hand below.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tests.cost_configs import borrow, commission, slippage
from tests.synthetic_snapshots import build_snapshot
from tests.test_fill_conventions import (
    LINEAR,
    LINEAR_CLOSE_S1,
    ONE_OPEN,
    ZERO_CLOSE,
    Paths,
    bars,
    linear_paths,
    linear_pnl,
    run_paths,
)
from tests.test_walking_skeleton import (
    AAA,
    BBB,
    LONG_AND_SHORT,
    S1,
    S2,
    S3,
    S4,
    make_config,
    open_intent,
    visible_entries,
)
from windtunnel.kernel import (
    ComponentConfig,
    CostKind,
    CostLineRow,
    FillRow,
    LedgerCashRow,
    LedgerPositionRow,
    Session,
)
from windtunnel.persistence import read_run_result
from windtunnel.run import run

BROKERAGE, TAF, CAT, BORROW = (
    CostKind.BROKERAGE,
    CostKind.FINRA_TAF,
    CostKind.CAT_FEE,
    CostKind.BORROW,
)
CONSTANT: Paths = {"AAA": [("10", "10")] * 5, "BBB": [("20", "20")] * 5}


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path / "data"


def short_bbb(session: Session, intent_id: str = "short") -> dict[str, Any]:
    return {"session": session, "intents": (open_intent(intent_id, "BBB", -1.0),)}


# Known-answer run with costs (ADR 0007; decision 5 on #57). The parameters make every
# fill price, trade value, commission line and borrow booking exact at its scale, so the
# closed form has no rounding terms; rounding is tested on the components. The SEC fee
# rate is 0 because no rate gives an exact cent on the slipped trade value 993.01 of BBB
# (decision 3 on the plan of #57); the SEC fee is covered in test_cost_components.py.
SLIPPAGE_BPS = Decimal(20)
BORROW_RATE = Decimal("0.18")
KNOWN_ANSWER_COSTS: dict[str, ComponentConfig] = {
    "commission": commission(
        per_share="0.02",
        min_per_order="1.50",
        max_pct_of_trade_value="0.01",
        taf_rate_per_share_sold="0.0002",
        taf_max_per_trade="8.30",
        cat_rate_per_share="0.0002",
    ),
    "borrow": borrow(str(BORROW_RATE), "ACT/360"),
    "slippage": slippage(str(SLIPPAGE_BPS)),
}
# Under (1, open), AAA +100 and BBB -50 fill at open S2: 10.2 and 19.9. With 20 bps:
# AAA 10.2 * 1.002 = 10.2204, v = 1,022.04; BBB 19.9 * 0.998 = 19.8602, v = 993.01.
# AAA: brokerage 100 * 0.02 = 2.00 (cap 10.2204), CAT 100 * 0.0002 = 0.02.
# BBB: brokerage 50 * 0.02 = 1.00 -> minimum 1.50 (cap 9.9301), TAF 50 * 0.0002 = 0.01,
# CAT 50 * 0.0002 = 0.01. No SEC fee or TAF on the buy (decision 4).
# Borrow on BBB -50: at S3 50 * close S2 19.6 * 0.18 / 360 = 0.49; at S4 50 * close S3
# 19.2 * 0.18 / 360 = 0.48; nothing after close S4 = period_end.
KNOWN_ANSWER_COST_LINES = (
    CostLineRow(S2, AAA, BROKERAGE, 1, Decimal("2.00")),
    CostLineRow(S2, AAA, CAT, 1, Decimal("0.02")),
    CostLineRow(S2, BBB, BROKERAGE, 2, Decimal("1.50")),
    CostLineRow(S2, BBB, TAF, 2, Decimal("0.01")),
    CostLineRow(S2, BBB, CAT, 2, Decimal("0.01")),
    CostLineRow(S3, BBB, BORROW, None, Decimal("0.49")),
    CostLineRow(S4, BBB, BORROW, None, Decimal("0.48")),
)


def known_answer_pnl_with_costs() -> Decimal:
    """Closed form: the zero-cost answer minus slippage, commission lines and borrow."""
    quantity = {"AAA": 100, "BBB": -50}
    open_s2 = {i: LINEAR_CLOSE_S1[i] + g for i, (g, _) in LINEAR.items()}
    close = {i: [LINEAR_CLOSE_S1[i] + k * (g + d) for k in (1, 2)] for i, (g, d) in LINEAR.items()}
    slippage_cost = SLIPPAGE_BPS / 10_000 * sum(abs(quantity[i]) * open_s2[i] for i in quantity)
    commission_lines = sum(
        (row.amount for row in KNOWN_ANSWER_COST_LINES if row.kind is not BORROW), Decimal(0)
    )
    # One night each from S2 and S3, valued at close S2 and close S3.
    borrow_cost = BORROW_RATE / 360 * abs(quantity["BBB"]) * sum(close["BBB"])
    return linear_pnl(ONE_OPEN) - slippage_cost - commission_lines - borrow_cost


def test_the_closed_form_with_costs() -> None:
    # 185 - 0.002 * (100 * 10.2 + 50 * 19.9) - 3.54 - 0.97 = 185 - 4.03 - 3.54 - 0.97
    assert known_answer_pnl_with_costs() == Decimal("176.46")


def test_known_answer_run_with_all_three_cost_components_non_zero(data_root: Path) -> None:
    completed, tables = run_paths(
        data_root, linear_paths(), LONG_AND_SHORT, fill_convention=ONE_OPEN, **KNOWN_ANSWER_COSTS
    )

    assert tables.fills == (
        FillRow(1, 1, S2, AAA, 100, Decimal("10.200000"), Decimal("10.220400")),
        FillRow(2, 2, S2, BBB, -50, Decimal("19.900000"), Decimal("19.860200")),
    )
    assert tables.cost_lines == KNOWN_ANSWER_COST_LINES
    # 100,000 - 1,022.04 + 993.01 - 3.54 = 99,967.43; then borrow 0.49 and 0.48.
    assert [row.cash for row in tables.ledger_cash] == [
        Decimal("100000.00"),
        Decimal("99967.43"),
        Decimal("99966.94"),
        Decimal("99966.46"),
    ]
    assert completed.performance_metrics.total_net_pnl == known_answer_pnl_with_costs()


# Wednesday 4 March 2026 (history) to Tuesday 10 March (period end), over a weekend.
WED, THU, FRI, MON, TUE = (Session(date(2026, 3, d)) for d in (4, 5, 6, 9, 10))
WEEK = (WED, THU, FRI, MON, TUE)


def test_a_short_held_over_a_weekend_up_to_period_end(data_root: Path) -> None:
    paths: Paths = {
        "AAA": [("10", "10")] * 5,
        "BBB": [("20", "20"), ("20", "20"), ("20", "20"), ("24", "24"), ("24", "24")],
    }
    snapshot_id = build_snapshot(data_root / "snapshots", WEEK, bars(paths, WEEK))
    config = make_config(
        snapshot_id,
        (short_bbb(THU),),
        history_start=WED,
        period_start=THU,
        period_end=TUE,
        borrow=borrow("0.18", "ACT/360"),
    )
    tables = read_run_result(run(config, data_root=data_root).run_dir).tables

    # BBB -50 (1,000 / close Thu 20) fills at open Fri. Monday's mark books Fri -> Mon,
    # 3 calendar days: 50 * 20 * 0.18 * 3 / 360 = 1.50. Tuesday's mark (period_end) books
    # Mon -> Tue on close Mon 24: 50 * 24 * 0.18 / 360 = 0.60. Nothing after period_end.
    # Commission and slippage are 0, so no other cost line (decision 4 on #57).
    assert tables.cost_lines == (
        CostLineRow(MON, BBB, BORROW, None, Decimal("1.50")),
        CostLineRow(TUE, BBB, BORROW, None, Decimal("0.60")),
    )
    assert tables.ledger_cash == (
        LedgerCashRow(THU, Decimal("100000.00")),
        LedgerCashRow(FRI, Decimal("101000.00")),
        LedgerCashRow(MON, Decimal("100998.50")),
        LedgerCashRow(TUE, Decimal("100997.90")),
    )


def test_a_short_from_a_zero_close_fill_is_charged_for_the_night_after_it(
    data_root: Path,
) -> None:
    # Decision 2 on #57. BBB -50 fills at close S1, booked in step 1 of S2 into the
    # ledger rows of S1; the mark of S2 charges the night S1 -> S2 on it. A second short
    # filled at close S4 = period_end is booked in the final step and pays nothing.
    # Each night: 50 * 20 * 0.18 / 360 = 0.50.
    _, tables = run_paths(
        data_root,
        CONSTANT,
        (short_bbb(S1), short_bbb(S4, "late")),
        fill_convention=ZERO_CLOSE,
        borrow=borrow("0.18", "ACT/360"),
    )

    assert tables.cost_lines == tuple(
        CostLineRow(s, BBB, BORROW, None, Decimal("0.50")) for s in (S2, S3, S4)
    )
    assert [r for r in tables.ledger_positions if r.session == S4] == [
        LedgerPositionRow(S4, BBB, -100, Decimal("20.000000"), False)
    ]


def test_a_short_reduced_by_an_offset_1_fill_is_charged_unreduced_for_the_night_before(
    data_root: Path,
) -> None:
    # Decision 2 on #57. BBB -50 fills at open S2. The decision at S2 opens AAA|BBB with
    # weights 1|1: 1,000 / 2 / 20 = 25 BBB bought, filled at open S3 and booked before
    # the mark of S3, which still charges the night S2 -> S3 on -50: 0.50. The mark of S4
    # charges -25: 25 * 20 * 0.18 / 360 = 0.25.
    cover = {
        "intent_id": "cover",
        "lifecycle": "open",
        "legs": ({"instrument": "AAA", "weight": 1.0}, {"instrument": "BBB", "weight": 1.0}),
        "strength": 1.0,
        "strategy_reference": "",
    }
    _, tables = run_paths(
        data_root,
        CONSTANT,
        (short_bbb(S1), {"session": S2, "intents": (cover,)}),
        fill_convention=ONE_OPEN,
        borrow=borrow("0.18", "ACT/360"),
    )

    assert tables.cost_lines == (
        CostLineRow(S3, BBB, BORROW, None, Decimal("0.50")),
        CostLineRow(S4, BBB, BORROW, None, Decimal("0.25")),
    )
    assert [(r.session, r.quantity) for r in tables.ledger_positions if r.instrument == BBB] == [
        (S2, -50),
        (S3, -25),
        (S4, -25),
    ]


def test_a_commission_line_is_charged_on_the_fill_price_after_slippage(data_root: Path) -> None:
    # #297: Portfolio accounting passes the fill's price after slippage to the commission.
    # BBB -50 at open S2 = 20 with 1000 bps slippage fills at 20 * 0.9 = 18.00; the SEC fee
    # of 1 % of the sale value is 0.01 * 50 * 18 = 9.00, not 10.00 at the reference price.
    _, tables = run_paths(
        data_root,
        CONSTANT,
        (short_bbb(S1),),
        commission=commission(sec_fee_rate_on_sale_value="0.01", max_pct_of_trade_value="1"),
        slippage=slippage("1000"),
    )

    assert tables.fills[0].reference_price == Decimal("20.000000")
    assert tables.fills[0].fill_price == Decimal("18.000000")
    assert [r for r in tables.cost_lines if r.kind is CostKind.SEC_FEE] == [
        CostLineRow(S2, BBB, CostKind.SEC_FEE, 1, Decimal("9.00"))
    ]


def test_zero_amounts_are_not_booked(data_root: Path) -> None:
    # Decision 4 on #57. AAA +100 and BBB -50 at 10 and 20 under (1, open). Brokerage
    # 0.01 per share, cap 100 %: 1.00 and 0.50. CAT 0.00001 per share: 0.001 and 0.0005, both 0.00
    # after rounding. Borrow rate 0 on the BBB short: 0.00. None of the zeros is booked.
    _, tables = run_paths(
        data_root,
        CONSTANT,
        LONG_AND_SHORT,
        commission=commission(
            per_share="0.01", max_pct_of_trade_value="1", cat_rate_per_share="0.00001"
        ),
        borrow=borrow("0", "ACT/365"),
    )

    assert tables.cost_lines == (
        CostLineRow(S2, AAA, BROKERAGE, 1, Decimal("1.00")),
        CostLineRow(S2, BBB, BROKERAGE, 2, Decimal("0.50")),
    )


def test_slippage_better_than_the_reference_price_fails_the_run(data_root: Path) -> None:
    with pytest.raises(RuntimeError, match=r"slippage is not adverse: buy at 9\.990000"):
        run_paths(
            data_root,
            CONSTANT,
            LONG_AND_SHORT,
            slippage=ComponentConfig("tests.components.favourable_slippage:FavourableSlippage", {}),
        )
    assert visible_entries(data_root / "runs") == []
