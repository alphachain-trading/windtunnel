"""Order management interface (ADR 0003, Order management; ADR 0008, Wiring)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Protocol

from windtunnel.kernel import (
    AllocationRow,
    AuditLegRow,
    AuditRecordRow,
    CostKind,
    ExpiryReason,
    FateKind,
    Fill,
    FillRow,
    Instrument,
    MarkPrice,
    Order,
    OrderRow,
    PriceField,
    Session,
)
from windtunnel.order_management.allocation import Allocation
from windtunnel.strategy_interface import Feedback, IntentBook, IntentKey, IntentStatus


class OrderManagement(Protocol):
    """The blotter, the audit trail and the mapping order → allocation → intent.

    Order and fill IDs come from counters here, in creation order (decision 1 on #53).
    Each intent's filled quantities and status are derived here from allocation outcomes
    (decision 2 on #59).
    """

    def record_audit(self, records: Sequence[AuditRecordRow], legs: Sequence[AuditLegRow]) -> None:
        """The pipeline: record a decision's strategy records and their legs.

        Called before the decision's orders are placed; an intent's first record is its
        `open`, and its records come in session order.
        """
        ...

    def filled_quantities(self, key: IntentKey) -> Mapping[Instrument, int]:
        """The intent's signed filled quantity per leg, nonzero legs only (read-only)."""
        ...

    def intent_status(self, key: IntentKey) -> IntentStatus | None:
        """The intent's status (ADR 0005, Status), None if it was never opened.

        Only defined when every allocation of the intent is settled, which ADR 0001
        guarantees at decision time; otherwise it raises.
        """
        ...

    def intent_book(
        self,
        strategy_id: str,
        previous: Session | None,
        marks: Mapping[Instrument, MarkPrice],
    ) -> IntentBook:
        """The strategy's intent book at decision time (ADR 0005, Intent book).

        Holds its active intents and those that are final and had a record in the
        `previous` decision (D4 on #60). Legs are valued at `marks`, the marks of step 2
        (D2 on #60); a leg with nonzero filled quantity without a mark fails the run
        (D13 on #60). Arithmetic as in `average_cost` (D5, D9, D10 on #60).
        """
        ...

    def feedback(self, strategy_id: str, previous: Session | None) -> Feedback:
        """The strategy's feedback: per record of the `previous` decision, in emission
        order, its fate and its allocations' outcomes in order-ID order (ADR 0005,
        Feedback); empty if `previous` is None."""
        ...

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
        """Engine, step 1: record a fill by order ID and assign its fill ID.

        The Engine passes the returned fill to Portfolio accounting.
        """
        ...

    def record_commission(self, fill_id: int, lines: Mapping[CostKind, Decimal]) -> None:
        """Engine, right after Portfolio accounting booked the fill: split the fill's
        commission lines, which Portfolio accounting computed and checked, onto the
        order's market allocations (D1 on #60, D2 on #61).

        Each line is apportioned pro rata by quantity in cents by the largest-remainder
        method, ties in processing order; an allocation's commission share is the sum of
        its shares (ADR 0003, Fills of net orders; ADR 0006, Commission shares). An
        unknown fill or a second report for one fill fails the run.
        """
        ...

    def record_expiry(
        self,
        order_id: int,
        fill_session: Session | None,
        price_field: PriceField,
        reason: ExpiryReason,
    ) -> None:
        """Engine, step 1 or the final step: record that an order expired unfilled.

        `fill_session` and `price_field` are its fill slot; `fill_session` is None if the
        slot lies after the period end. An expiry reaches only Order management.
        """
        ...

    def fate_counts(self, session: Session) -> Mapping[FateKind, int]:
        """The number of records per fate decided on `session`, every fate listed.

        For the Engine's session summary (decision 1 on #83, D7 on #59): counts only,
        no intent keys, so the Engine still knows no intents.
        """
        ...

    def audit_records_table(self) -> tuple[AuditRecordRow, ...]:
        """The `audit_records` rows, in recording order."""
        ...

    def audit_legs_table(self) -> tuple[AuditLegRow, ...]:
        """The `audit_legs` rows, in recording order."""
        ...

    def allocations_table(self) -> tuple[AllocationRow, ...]:
        """The `allocations` result table, every allocation settled.

        `commission_share` of a filled market allocation is its attributed share of the
        fill's commission; 0.00 when expired. A fill without attributed commission fails
        the run (D1 on #60).
        """
        ...

    def orders_table(self) -> tuple[OrderRow, ...]:
        """The `orders` result table; every order is filled or expired."""
        ...

    def fills_table(self) -> tuple[FillRow, ...]:
        """The `fills` result table."""
        ...
