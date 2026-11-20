"""The in-memory Order management of one run (ADR 0003, Order management).

Stage 1 subset: market allocations, one complete fill per order; crosses are #61, the
audit trail #59, allocation outcomes and feedback #60.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from windtunnel.kernel import (
    ExpiryReason,
    Fill,
    FillRow,
    Instrument,
    Order,
    OrderRow,
    OrderStatus,
    PriceField,
    Session,
)
from windtunnel.order_management.allocation import Allocation


class OrderManagementError(RuntimeError):
    """An order or fill breaks Order management's invariants; the run fails."""


@dataclass(frozen=True, slots=True)
class _Entry:
    order: Order
    allocations: tuple[Allocation, ...]


@dataclass(frozen=True, slots=True)
class _Expiry:
    fill_session: Session | None
    price_field: PriceField
    reason: ExpiryReason


class InMemoryOrderManagement:
    """Implements `OrderManagement`. Order and fill IDs count up from 1 in creation order."""

    def __init__(self) -> None:
        self._entries: dict[int, _Entry] = {}
        self._fills: dict[int, Fill] = {}
        self._fill_of_order: dict[int, int] = {}
        self._expiries: dict[int, _Expiry] = {}

    def place_order(
        self, decision_session: Session, instrument: Instrument, allocations: Sequence[Allocation]
    ) -> Order:
        allocations = tuple(allocations)
        if not allocations:
            raise OrderManagementError(f"an order on {instrument} needs at least one allocation")
        for allocation in allocations:
            if allocation.instrument != instrument:
                raise OrderManagementError(
                    f"allocation on {allocation.instrument} placed with an order on {instrument}"
                )
        order = Order(
            order_id=len(self._entries) + 1,
            decision_session=decision_session,
            instrument=instrument,
            quantity=sum(a.quantity for a in allocations),
        )
        self._entries[order.order_id] = _Entry(order, allocations)
        return order

    def record_fill(
        self,
        order_id: int,
        session: Session,
        price_field: PriceField,
        quantity: int,
        reference_price: Decimal,
        fill_price: Decimal,
    ) -> Fill:
        entry = self._open_entry(order_id, "fill")
        if quantity != entry.order.quantity:
            raise OrderManagementError(
                f"order {order_id}: fill quantity {quantity} != order quantity "
                f"{entry.order.quantity}; partial fills are #42"
            )
        fill = Fill(
            fill_id=len(self._fills) + 1,
            order_id=order_id,
            instrument=entry.order.instrument,
            session=session,
            price_field=price_field,
            quantity=quantity,
            reference_price=reference_price,
            fill_price=fill_price,
        )
        self._fills[fill.fill_id] = fill
        self._fill_of_order[order_id] = fill.fill_id
        return fill

    def record_expiry(
        self,
        order_id: int,
        fill_session: Session | None,
        price_field: PriceField,
        reason: ExpiryReason,
    ) -> None:
        self._open_entry(order_id, "expiry")
        self._expiries[order_id] = _Expiry(fill_session, price_field, ExpiryReason(reason))

    def _open_entry(self, order_id: int, what: str) -> _Entry:
        entry = self._entries.get(order_id)
        if entry is None:
            raise OrderManagementError(f"{what} for unknown order {order_id}")
        if order_id in self._fill_of_order:
            raise OrderManagementError(f"{what} for order {order_id}, which is already filled")
        if order_id in self._expiries:
            raise OrderManagementError(f"{what} for order {order_id}, which has already expired")
        return entry

    def allocations_of(self, order_id: int) -> tuple[Allocation, ...]:
        """The market allocations an order carries (the mapping order → allocation → intent)."""
        return self._entries[order_id].allocations

    def orders_table(self) -> tuple[OrderRow, ...]:
        rows = []
        for order_id, entry in self._entries.items():
            fill_id = self._fill_of_order.get(order_id)
            expiry = self._expiries.get(order_id)
            fill_session: Session | None
            reason: ExpiryReason | None
            if fill_id is not None:
                fill = self._fills[fill_id]
                fill_session, price_field = fill.session, fill.price_field
                status, reason = OrderStatus.FILLED, None
            elif expiry is not None:
                fill_session, price_field = expiry.fill_session, expiry.price_field
                status, reason = OrderStatus.EXPIRED, expiry.reason
            else:
                raise OrderManagementError(f"order {order_id} has neither a fill nor an expiry")
            rows.append(
                OrderRow(
                    order_id=order_id,
                    decision_session=entry.order.decision_session,
                    instrument=entry.order.instrument,
                    quantity=entry.order.quantity,
                    fill_session=fill_session,
                    price_field=price_field,
                    status=status,
                    expiry_reason=reason,
                )
            )
        return tuple(rows)

    def fills_table(self) -> tuple[FillRow, ...]:
        return tuple(
            FillRow(
                fill_id=f.fill_id,
                order_id=f.order_id,
                session=f.session,
                instrument=f.instrument,
                quantity=f.quantity,
                reference_price=f.reference_price,
                fill_price=f.fill_price,
            )
            for f in self._fills.values()
        )
