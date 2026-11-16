"""The float/Decimal boundary (ADR 0006, Float/Decimal boundary)."""

from __future__ import annotations

from decimal import Decimal

PRICE_SCALE = 6
"""Decimal places of every price column (ADR 0006)."""

CASH_SCALE = 2
"""Decimal places of every cash amount (ADR 0006)."""


def float_to_price(value: float) -> Decimal:
    """The exact `Decimal` of a finite float, quantized to `PRICE_SCALE`, half-even."""
    raise NotImplementedError
