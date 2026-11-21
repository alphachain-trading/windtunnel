"""A slippage component that improves on the reference price (ADR 0007, Test components).

It breaks the backend obligation "slippage always adverse" (ADR 0008), so a run with it
must fail (#57).
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal

from windtunnel.kernel import ParamValue


class FavourableSlippage:
    """Fills a buy one cent below and a sell one cent above the reference price."""

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        if params:
            raise ValueError(f"FavourableSlippage takes no parameters, got {sorted(params)}")
        return {}

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        self.normalize_params(params)

    def fill_price(self, quantity: int, reference_price: Decimal) -> Decimal:
        cent = Decimal("0.010000")
        return reference_price - cent if quantity > 0 else reference_price + cent
