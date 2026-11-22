"""Largest-remainder apportionment on the component (D10 on #61; ADR 0003, Netting and
Fills of net orders; ADR 0006, Commission shares)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from windtunnel.kernel import CostKind
from windtunnel.order_management import apportion
from windtunnel.order_management.apportionment import commission_shares


@pytest.mark.parametrize(
    ("units", "weights", "expected"),
    [
        # Rests 10, 60, 40 of 110: the remaining share goes to the largest fractional
        # part; plain processing order would give 10 / 54 / 36.
        (100, (10, 60, 40), (9, 55, 36)),
        # Equal rests: the tie goes to the first in processing order, not the last.
        (100, (100, 100, 100), (34, 33, 33)),
        # 0.03 over five equal allocations: never negative (half-even with the last
        # taking the difference would give 1 / 1 / 1 / 1 / -1).
        (3, (1, 1, 1, 1, 1), (1, 1, 1, 0, 0)),
        # Exact: the ADR 0003 example's larger side, 100 crossed against 60 and 60.
        (100, (60, 60), (50, 50)),
        # More units than weight: 100 cents over 20 and 20 shares.
        (100, (20, 20), (50, 50)),
        (0, (5, 7), (0, 0)),
    ],
    ids=["largest-fraction", "tie-first", "never-negative", "exact", "units-above", "zero"],
)
def test_apportion(units: int, weights: tuple[int, ...], expected: tuple[int, ...]) -> None:
    assert apportion(units, weights) == expected


@pytest.mark.parametrize(("units", "weights"), [(1, ()), (1, (1, 0)), (1, (2, -1)), (-1, (1,))])
def test_apportion_rejects_invalid_input(units: int, weights: tuple[int, ...]) -> None:
    with pytest.raises(ValueError, match="apportion needs"):
        apportion(units, weights)


def test_commission_shares_split_each_line_and_sum() -> None:
    # Case (c) of #61, the AAA order (a 3, b 1): brokerage 13 cents gives a 9 rest 3 and
    # b 3 rest 1, the remaining cent to a; CAT 14 cents gives 10 and 3 with equal rests,
    # the tie to a. a 0.10 + 0.11 = 0.21, b 0.03 + 0.03 = 0.06. Splitting the sum of
    # 27 cents would give 0.20 / 0.07. Sells weigh by |quantity|.
    lines = {CostKind.BROKERAGE: Decimal("0.13"), CostKind.CAT_FEE: Decimal("0.14")}
    assert commission_shares(lines, (3, 1)) == (Decimal("0.21"), Decimal("0.06"))
    assert commission_shares(lines, (-3, -1)) == (Decimal("0.21"), Decimal("0.06"))


def test_commission_shares_without_lines_are_zero() -> None:
    assert commission_shares({}, (2, 5)) == (Decimal("0.00"), Decimal("0.00"))
