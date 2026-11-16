"""The float/Decimal boundary (ADR 0006, Float/Decimal boundary; ADR 0008, kernel row)."""

from __future__ import annotations

from decimal import Decimal
from typing import Final

# Column scales of ADR 0006, Column types, as quanta for Decimal.quantize.
PRICE_QUANTUM: Final = Decimal("0.000001")
CASH_QUANTUM: Final = Decimal("0.01")


def price_from_float(value: float) -> Decimal:
    """The exact Decimal of a float, quantized to scale 6 with ROUND_HALF_EVEN.

    One of the two kernel functions ADR 0008 allows.
    """
    raise NotImplementedError("#53: implemented in the kernel commit")
