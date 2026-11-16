"""Order management interface (ADR 0003, Order management; ADR 0008, Wiring)."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Protocol

from windtunnel.kernel import Fill, FillRow, Instrument, Order, OrderRow, PriceField, Session
from windtunnel.order_management.allocation import Allocation


class OrderManagement(Protocol):
    """The blotter and the mapping order → allocation → intent.

    Order and fill IDs come from counters here, in creation order (decision 1 on #53).
    """

    def place_order(
        self, decision_session: Session, instrument: Instrument, allocations: Sequence[Allocation]
    ) -> Order:
        """Netting: record an order carrying its market allocations and assign its ID.

        The order's quantity is the sum of the allocations' quantities.
        """
        ...

    def record_fill(
        self,
        order_id: int,
        session: Session,
        price_field: PriceField,
        quantity: int,
        reference_price: Decimal,
        fill_price: Decimal,
    ) -> Fill:
        """Engine, step 1: record a fill by order ID and assign its fill ID."""
        ...

    def orders_table(self) -> tuple[OrderRow, ...]:
        """The `orders` result table."""
        ...

    def fills_table(self) -> tuple[FillRow, ...]:
        """The `fills` result table."""
        ...
