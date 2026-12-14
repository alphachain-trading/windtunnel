"""Order management interface (ADR 0003, Order management; ADR 0008, Wiring)."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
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
    FillSlot,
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
    Each intent's filled quantities and status are derived here from allocation outcomes,
    crossed and market alike (decision 2 on #59, D11 on #61).
    """

    def record_audit(self, records: Sequence[AuditRecordRow], legs: Sequence[AuditLegRow]) -> None:
        """The pipeline: record a decision's strategy records and their legs.

        Called before the decision's orders are placed, so every allocation's intent has
        a record. The pipeline guarantees that an intent's first record is its `open` and
        that a call holds at most one record per intent. A record that is not after the
        intent's previous one fails the run before anything is recorded.
        """
        ...

    def filled_quantities(self, key: IntentKey) -> Mapping[Instrument, int]:
        """The intent's signed filled quantity per leg, nonzero legs only (read-only)."""
        ...

    def intent_status(self, key: IntentKey) -> IntentStatus | None:
        """The intent's status (ADR 0005, Status), None if it was never opened.

        Crossed allocations count like market ones: active if any allocation filled,
        expired if all expired (D11 on #61). Only defined when every allocation of the
        intent, crossed or market, is settled, which ADR 0001 guarantees at decision time;
        otherwise it raises.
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
        (D13 on #60). Arithmetic as in `windtunnel.intent_pnl` (D5, D9, D10 on #60; D1 on #65).
        """
        ...

    def feedback(self, strategy_id: str, previous: Session | None) -> Feedback:
        """The strategy's feedback: per record of the `previous` decision, in emission
        order, its fate and its allocations' outcomes by instrument, crossed before market
        (ADR 0005, Feedback; D7 on #61); empty if `previous` is None."""
        ...

    def place_order(
        self, decision_session: Session, instrument: Instrument, allocations: Sequence[Allocation]
    ) -> Order:
        """Netting: record an order carrying its market allocations and assign its ID.

        Netting guarantees that there is at least one allocation, that all are on
        `instrument`, and that each belongs to an intent with an audit record. The order's
        quantity is the sum of the allocations' quantities.
        """
        ...

    def record_crosses(
        self, decision_session: Session, instrument: Instrument, allocations: Sequence[Allocation]
    ) -> None:
        """Netting: record the crossed allocations on `instrument` from one decision, in
        processing order (ADR 0003, Netting; D4 on #61).

        Netting guarantees that there is at least one, that all are on `instrument`, and
        that each belongs to an intent with an audit record. It also guarantees that they
        are nonzero, offset exactly and include at most one per intent leg. A cross
        recorded after the decision's crosses were settled fails the run. They stay
        unsettled until the Engine calls `settle_crosses` or `expire_crosses`.
        """
        ...

    def settle_crosses(
        self,
        decision_session: Session,
        slot: FillSlot,
        reference_price: Callable[[Instrument], Decimal | None],
    ) -> None:
        """Engine, step 1: settle the crosses of the decision of `decision_session`, whose
        fill slot `slot` is due, in the same pass as its net orders (D1 on #61).

        Each crossed allocation fills at `reference_price(instrument)`, the Engine's
        reference price at `slot`, with no commission and no slippage, or expires with
        "missing price" if it is None (ADR 0003, Internal crosses). A decision without
        crosses is a no-op; settling one decision twice fails the run.
        """
        ...

    def expire_crosses(self, decision_session: Session) -> None:
        """Engine, final step: expire the crosses of the decision of `decision_session`,
        whose fill slot lies after the period end, with "after end of period" (D1 on #61).

        A decision without crosses is a no-op; settling one decision twice fails the run.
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
        """The `allocations` result table, every allocation, crossed or market, settled.

        Per decision and instrument the crossed allocations come before the market ones,
        each in processing order. `commission_share` of a filled market allocation is its
        share of the fill's commission lines; 0.00 when crossed or expired. A fill without
        commission lines recorded fails the run (D1 on #60).
        """
        ...

    def orders_table(self) -> tuple[OrderRow, ...]:
        """The `orders` result table; every order is filled or expired."""
        ...

    def fills_table(self) -> tuple[FillRow, ...]:
        """The `fills` result table."""
        ...
