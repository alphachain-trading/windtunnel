"""The average-cost formulas of the intent book on the component (D5, D9, D10 on #60).

Pure formulas are tested here (ADR 0007, Kinds of evidence and test level); the intent
book through Run is in tests/test_intent_book_feedback.py. All values are invented.
"""

from __future__ import annotations

from decimal import Decimal, Inexact

import pytest

from windtunnel.order_management.average_cost import (
    FLAT,
    LegPosition,
    apply_allocation,
    unrealized_pnl,
)


def leg(quantity: int, average: str | None, realized: str) -> LegPosition:
    return LegPosition(quantity, None if average is None else Decimal(average), Decimal(realized))


def fills(*steps: tuple[int, str]) -> LegPosition:
    position = FLAT
    for quantity, price in steps:
        position = apply_allocation(position, quantity, Decimal(price))
    return position


def test_the_first_fill_opens_at_its_price() -> None:
    assert fills((100, "10.000000")) == leg(100, "10.000000", "0.00")


def test_a_growing_fill_rounds_the_average_half_even_at_scale_6() -> None:
    # (54 * 10.00 + 10 * 10.01) / 64 = 640.10 / 64 = 10.0015625, a tie: half-even 10.001562.
    assert fills((54, "10.000000"), (10, "10.010000")) == leg(64, "10.001562", "0.00")
    # (2 * 10.00 + 1 * 10.01) / 3 = 10.00333... -> 10.003333.
    assert fills((2, "10.000000"), (1, "10.010000")) == leg(3, "10.003333", "0.00")


def test_a_reducing_fill_realizes_at_scale_2_and_keeps_the_average() -> None:
    # (10.001562 - 15.50) * (-24) = 131.962512 -> 131.96.
    start = leg(64, "10.001562", "0.00")
    assert apply_allocation(start, -24, Decimal("15.500000")) == leg(40, "10.001562", "131.96")


def test_realized_pnl_is_quantized_per_fill_and_summed() -> None:
    # Each sale of 1 share at 10.005 above an average of 10.00 realizes 0.005 -> 0.00
    # (half-even), so two sales sum to 0.00, not to a rounded 0.01.
    position = fills((3, "10.000000"), (-1, "10.005000"), (-1, "10.005000"))
    assert position == leg(1, "10.000000", "0.00")


def test_a_short_leg_reduced_at_a_lower_price_realizes_a_gain() -> None:
    # (20.00 - 18.00) * 30 = 60.00.
    assert fills((-100, "20.000000"), (30, "18.000000")) == leg(-70, "20.000000", "60.00")


def test_a_flip_realizes_the_reducing_part_and_opens_the_rest_at_the_fill_price() -> None:
    # Long 100 at 10.00, sell 150 at 12.00: (10 - 12) * (-100) = 200.00; short 50 at 12.
    assert fills((100, "10.000000"), (-150, "12.000000")) == leg(-50, "12.000000", "200.00")
    # Short 50 at 12.00, buy 80 at 11.00: (12 - 11) * 50 = 50.00; long 30 at 11.
    assert fills((-50, "12.000000"), (80, "11.000000")) == leg(30, "11.000000", "50.00")


def test_the_average_restarts_from_zero_quantity() -> None:
    # Buy at 10, sell all at 12 (+200.00), buy again at 11: the average is 11, not a blend.
    position = fills((100, "10.000000"), (-100, "12.000000"))
    assert position == leg(0, None, "200.00")
    assert apply_allocation(position, 50, Decimal("11.000000")) == leg(50, "11.000000", "200.00")


def test_unrealized_pnl_is_mark_minus_average_times_quantity_at_scale_2() -> None:
    # (16.00 - 10.001562) * 40 = 239.93752 -> 239.94; a short gains when the mark falls.
    assert unrealized_pnl(leg(40, "10.001562", "0.00"), Decimal("16.000000")) == Decimal("239.94")
    assert unrealized_pnl(leg(-10, "20.000000", "0.00"), Decimal("19.500000")) == Decimal("5.00")
    assert unrealized_pnl(FLAT, Decimal("99.000000")) == Decimal("0.00")


def test_a_product_beyond_precision_38_fails_instead_of_rounding() -> None:
    # (2.000001 - 1.000001) * (10**38 + 1) needs more than 38 significant digits.
    huge = leg(10**38 + 1, "1.000001", "0.00")
    with pytest.raises(Inexact):
        unrealized_pnl(huge, Decimal("2.000001"))
