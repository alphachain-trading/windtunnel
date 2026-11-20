"""Slippage interface (ADR 0003; ADR 0004, Costs; glossary: Slippage)."""

from __future__ import annotations

from decimal import Decimal
from typing import Protocol


class Slippage(Protocol):
    """The adverse difference between the reference price and the fill price.

    Run constructs it as `Class(params)` from the run config's `slippage`.
    """

    def fill_price(self, quantity: int, reference_price: Decimal) -> Decimal:
        """The fill price of an order of signed `quantity` at `reference_price`.

        Called by the backend. Scale 6 and never better than the reference price: at or
        above it for a buy, at or below it for a sell; the backend fails the run otherwise.
        """
        ...
