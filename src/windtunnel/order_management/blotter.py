"""Order management: order and fill IDs, the blotter and order → allocation → intent."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from windtunnel.kernel import Fill, FillSlot, Order, OrderRow, Session
from windtunnel.order_management.allocations import Allocation


class OrderManagement:
    """Keeps the blotter of one run and assigns order and fill IDs in creation order."""

    def create_orders(
        self,
        decision_session: Session,
        fill_slot: FillSlot,
        allocations: Sequence[Allocation],
    ) -> list[Order]:
        """One order per instrument from the market allocations, carrying them.

        Instruments whose allocations sum to zero get no order.
        """
        raise NotImplementedError

    def book_fill(
        self,
        order_id: int,
        session: Session,
        quantity: int,
        reference_price: Decimal,
        fill_price: Decimal,
    ) -> Fill:
        """Records the one complete fill of an order and returns it with its fill ID."""
        raise NotImplementedError

    def allocations(self, order_id: int) -> tuple[Allocation, ...]:
        raise NotImplementedError

    def orders(self) -> tuple[OrderRow, ...]:
        """The `orders` result table."""
        raise NotImplementedError

    def fills(self) -> tuple[Fill, ...]:
        """The `fills` result table."""
        raise NotImplementedError
