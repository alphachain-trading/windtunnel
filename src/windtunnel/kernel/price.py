"""The float/Decimal boundary (ADR 0006, Float/Decimal boundary; ADR 0008, kernel row)."""

from __future__ import annotations

import math
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Final

# Column scales of ADR 0006, Column types, as quanta for Decimal.quantize.
PRICE_QUANTUM: Final = Decimal("0.000001")
CASH_QUANTUM: Final = Decimal("0.01")


def price_from_float(value: float) -> Decimal:
    """The exact Decimal of a float, quantized to scale 6 with ROUND_HALF_EVEN.

    A pure kernel function under ADR 0008's criterion (construction of a price). A
    non-finite value is an error.
    """
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise ValueError(f"a price must be a finite number, got {value!r}")
    return Decimal(value).quantize(PRICE_QUANTUM, rounding=ROUND_HALF_EVEN)
