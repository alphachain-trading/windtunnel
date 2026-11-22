"""The cross split of netting on the component (ADR 0003, Netting; D10 on #61)."""

from __future__ import annotations

import pytest

from windtunnel.decision_pipeline.netting import cross_split


@pytest.mark.parametrize(
    ("quantities", "crossed"),
    [
        # ADR 0003's example: X sells 100, Y and Z buy 60 each; 50 / 50 crossed, exact.
        ((-100, 60, 60), (-100, 50, 50)),
        # 100 sold against buys 10 / 60 / 40: the largest fractional part gets the
        # remaining share (9 / 55 / 36), not the first in processing order.
        ((-100, 10, 60, 40), (-100, 9, 55, 36)),
        # Case (b) of #61 in processing order (close a, s1, s2, then b): equal rests, the
        # tie to the first, a.
        ((-100, -100, -100, 100), (-34, -33, -33, 100)),
        # Full cancellation: both sides cross in full, no market part.
        ((-100, 100), (-100, 100)),
        # One side only: nothing crosses.
        ((50, 30), (0, 0)),
        ((-7,), (0,)),
    ],
    ids=["adr-example", "largest-fraction", "tie-processing-order", "cancel", "one-side", "single"],
)
def test_cross_split(quantities: tuple[int, ...], crossed: tuple[int, ...]) -> None:
    assert cross_split(quantities) == crossed


def test_cross_split_rejects_a_zero_quantity() -> None:
    with pytest.raises(ValueError, match="nonzero"):
        cross_split((5, 0, -3))
