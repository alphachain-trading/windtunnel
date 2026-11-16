"""Fill (glossary: Fill)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from windtunnel.kernel.fill_convention import PriceField
from windtunnel.kernel.instrument import Instrument
from windtunnel.kernel.session import Session


@dataclass(frozen=True, slots=True)
class Fill:
    """One execution of an order, booked by Portfolio accounting in step 1 (ADR 0001).

    `session` and `price_field` are the fill slot. `reference_price` and `fill_price`
    are at scale 6; the fill price equals the reference price before slippage.
    """

    fill_id: int
    order_id: int
    instrument: Instrument
    session: Session
    price_field: PriceField
    quantity: int
    reference_price: Decimal
    fill_price: Decimal

    def __post_init__(self) -> None:
        if isinstance(self.quantity, bool) or not isinstance(self.quantity, int):
            raise ValueError(f"fill quantity must be an int, got {self.quantity!r}")
        if self.quantity == 0:
            raise ValueError("fill quantity must not be zero")
        for name in ("reference_price", "fill_price"):
            value = getattr(self, name)
            if not isinstance(value, Decimal) or not value.is_finite():
                raise ValueError(f"fill {name} must be a finite Decimal, got {value!r}")
