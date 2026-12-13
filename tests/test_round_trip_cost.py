"""`round_trip_cost` on hand-derived inputs (#297; ADR 0008, Cost model).

The inputs are the realized legs of the pairs-trading Path C of `tests/test_pairs_trading.py`:
a long leg of 538 shares at 12.638626 (exited at 12.748636) and a short leg of 150 shares
at 22.50, held 5 calendar days. Every expected value is derived by hand below.
"""

from __future__ import annotations

from decimal import Decimal

from windtunnel.components.borrow.flat_borrow import FlatBorrow
from windtunnel.components.commission.ibkr_fixed import IbkrFixed
from windtunnel.components.slippage.fixed_bps import FixedBpsSlippage
from windtunnel.cost_model import RoundTripCost, RoundTripLeg, round_trip_cost

COMMISSION = IbkrFixed(
    {
        "per_share": "0.005",
        "min_per_order": "1.00",
        "max_pct_of_trade_value": "0.01",
        "sec_fee_rate_on_sale_value": "0.0000278",
        "taf_rate_per_share_sold": "0.000166",
        "taf_max_per_trade": "8.30",
        "cat_rate_per_share": "0.000035",
    }
)
SLIPPAGE = FixedBpsSlippage({"bps": "2"})
BORROW = FlatBorrow({"borrow_rate_annual": "0.032", "day_count": "ACT/360"})

LEGS = [
    RoundTripLeg(538, Decimal("12.638626"), Decimal("12.748636")),
    RoundTripLeg(-150, Decimal("22.500000"), Decimal("22.500000")),
]


def cost(legs: list[RoundTripLeg], days: int) -> RoundTripCost:
    return round_trip_cost(COMMISSION, SLIPPAGE, BORROW, legs, days)


def test_the_round_trip_of_the_realized_path_c_legs() -> None:
    # Fills (brokerage, SEC, TAF, CAT), fill price = reference +- 2 bps at scale 6:
    #  +538 @ 12.641154: 2.69 (538 * 0.005), 0, 0, 0.02 (538 * 0.000035 = 0.019)
    #  -538 @ 12.746086: 2.69, 0.19 (0.0000278 * 6857.2), 0.09 (538 * 0.000166), 0.02
    #  -150 @ 22.495500: 1.00 (minimum), 0.09, 0.02, 0.01
    #  +150 @ 22.504500: 1.00, 0, 0, 0.01
    # commission = 2.71 + 2.99 + 1.12 + 1.01 = 7.83
    # slippage = 538 * 0.002528 + 538 * 0.00255 + 150 * 0.0045 * 2 = 4.081964
    # borrow = 150 * 22.50 * 0.032 * 5 / 360 = 1.50
    result = cost(LEGS, 5)
    assert result == RoundTripCost(
        commission=Decimal("7.83"), slippage=Decimal("4.081964"), borrow=Decimal("1.50")
    )
    assert result.total == Decimal("13.411964")


def test_equal_reference_prices_give_twice_the_entry_slippage() -> None:
    same = [RoundTripLeg(538, Decimal("12.638626"), Decimal("12.638626")), LEGS[1]]
    # 538 * 0.002528 * 2 + 150 * 0.0045 * 2 = 2.720128 + 1.35 = 4.070128 (not 4.081964)
    assert cost(same, 5).slippage == Decimal("4.070128")


def test_borrow_is_charged_on_the_short_leg_only() -> None:
    long_only = [LEGS[0]]
    assert cost(long_only, 5).borrow == Decimal("0.00")


def test_a_leg_set_without_a_short_leg_books_no_borrow_but_all_commission() -> None:
    # +538 buy 2.71 and -538 sell 2.69 + 0.19 + 0.09 + 0.02 = 2.99
    assert cost([LEGS[0]], 5).commission == Decimal("5.70")


def test_slippage_is_not_rounded_to_the_cent() -> None:
    assert cost(LEGS, 5).slippage != Decimal("4.08")
