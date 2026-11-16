"""Orders and fills (GLOSSARY: Order, Fill)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from windtunnel.kernel.market import FillSlot, Instrument, Session


@dataclass(frozen=True, slots=True)
class Order:
    """A market order for one instrument from one decision, valid for one fill slot.

    `quantity` is signed and nonzero. The order ID comes from Order management in
    creation order.
    """

    order_id: int
    decision_session: Session
    instrument: Instrument
    quantity: int
    fill_slot: FillSlot

    def __post_init__(self) -> None:
        if self.quantity == 0:
            raise ValueError(f"order {self.order_id}: quantity must be nonzero")


@dataclass(frozen=True, slots=True)
class Fill:
    """One complete execution of an order; also a row of the `fills` result table.

    Prices are at scale 6 (ADR 0006); the fill ID comes from Order management in
    creation order.
    """

    fill_id: int
    order_id: int
    session: Session
    instrument: Instrument
    quantity: int
    reference_price: Decimal
    fill_price: Decimal
