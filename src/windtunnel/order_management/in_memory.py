"""The in-memory Order management of one run (ADR 0003, Order management).

Stage 1 subset: market allocations, one complete fill per order; crosses are #61.
Filled quantities and statuses are derived here from allocation outcomes and the audit
trail (decision 2 on #59), so the pipeline and the intent book share one count. The
commission of each fill comes from Portfolio accounting through the Engine (D1 on #60).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType

from windtunnel.kernel import (
    AllocationKind,
    AllocationOutcome,
    AllocationRow,
    AuditLegRow,
    AuditRecordRow,
    ExpiryReason,
    FateKind,
    Fill,
    FillRow,
    Instrument,
    Lifecycle,
    MarkPrice,
    Order,
    OrderRow,
    OrderStatus,
    PriceField,
    Session,
)
from windtunnel.order_management.allocation import Allocation
from windtunnel.order_management.average_cost import (
    FLAT,
    LegPosition,
    apply_fill,
    exact_sum,
    unrealized_pnl,
)
from windtunnel.strategy_interface import (
    AllocationFeedback,
    Expired,
    Fate,
    Feedback,
    Filled,
    IntentBook,
    IntentBookEntry,
    IntentBookLeg,
    IntentKey,
    IntentPnl,
    IntentStatus,
    Passed,
    RecordFeedback,
    RejectedUnsizable,
    Scaled,
    Vetoed,
)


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
        # The commission attributed to each fill (D1 on #60); read only through
        # `_commission_of`.
        self._commission: dict[int, Decimal] = {}
        self._expiries: dict[int, _Expiry] = {}
        # The audit trail, and per intent its records in session order, its orders and
        # its nonzero filled quantities per leg.
        self._audit_records: list[AuditRecordRow] = []
        self._audit_legs: list[AuditLegRow] = []
        self._records_of: dict[IntentKey, list[AuditRecordRow]] = {}
        # The intents not yet final, in the order of their `open` (D18 on #60): keys only;
        # status, quantities and PnL stay derived from the allocations.
        self._not_final: dict[IntentKey, None] = {}
        self._records_on: dict[Session, list[AuditRecordRow]] = {}
        self._legs_of: dict[tuple[IntentKey, Session], list[AuditLegRow]] = {}
        self._orders_of: dict[IntentKey, list[int]] = {}
        self._filled: dict[IntentKey, dict[Instrument, int]] = {}

    def record_audit(self, records: Sequence[AuditRecordRow], legs: Sequence[AuditLegRow]) -> None:
        for record in records:
            key = (record.strategy_id, record.intent_id)
            history = self._records_of.setdefault(key, [])
            if history and history[-1].session >= record.session:
                raise OrderManagementError(
                    f"record of {key} on {record.session} after one on {history[-1].session}"
                )
            if not history and record.lifecycle is not Lifecycle.OPEN:
                raise OrderManagementError(f"first record of {key} is not an open")
            if not history:
                self._not_final[key] = None
            history.append(record)
            self._audit_records.append(record)
            self._records_on.setdefault(record.session, []).append(record)
        for leg in legs:
            self._legs_of.setdefault(((leg.strategy_id, leg.intent_id), leg.session), []).append(
                leg
            )
        self._audit_legs.extend(legs)

    def filled_quantities(self, key: IntentKey) -> Mapping[Instrument, int]:
        return MappingProxyType(dict(self._filled.get(key, {})))

    def intent_status(self, key: IntentKey) -> IntentStatus | None:
        records = self._records_of.get(key)
        if not records:
            return None
        if records[0].fate is FateKind.VETOED:
            return IntentStatus.VETOED
        if records[0].fate is FateKind.REJECTED_UNSIZABLE:
            return IntentStatus.REJECTED
        orders = self._orders_of.get(key, [])
        unsettled = [o for o in orders if o not in self._fill_of_order and o not in self._expiries]
        if unsettled:
            raise OrderManagementError(f"status of {key} asked with unsettled orders {unsettled}")
        if records[-1].lifecycle is Lifecycle.CLOSE and not self._filled.get(key):
            return IntentStatus.CLOSED
        if any(o in self._fill_of_order for o in orders):
            return IntentStatus.ACTIVE
        if not orders:
            # A passed `open` always has allocations (decision D4 on #59).
            raise OrderManagementError(f"intent {key} passed its open without allocations")
        return IntentStatus.EXPIRED

    def intent_book(self, strategy_id: str, marks: Mapping[Instrument, MarkPrice]) -> IntentBook:
        # Only the intents not yet final (D18 on #60). One found final enters the book a
        # last time and leaves the index: in Stage 1 an intent becomes final only through
        # a record of the previous decision, so this is D4's set.
        book: dict[str, IntentBookEntry] = {}
        for key in list(self._not_final):
            if key[0] != strategy_id:
                continue
            status = self.intent_status(key)
            assert status is not None  # an indexed intent has its open
            book[key[1]] = self._entry(key, status, marks)
            if status is not IntentStatus.ACTIVE:
                del self._not_final[key]
        return MappingProxyType(book)

    def _entry(
        self, key: IntentKey, status: IntentStatus, marks: Mapping[Instrument, MarkPrice]
    ) -> IntentBookEntry:
        records = self._records_of[key]
        # Weights and strength in force: the last record neither vetoed nor rejected as
        # unsizable, a scaled one's own; none after a close (D3, D8 on #60).
        in_force = next(
            (
                r
                for r in reversed(records)
                if r.fate not in (FateKind.VETOED, FateKind.REJECTED_UNSIZABLE)
            ),
            None,
        )
        if in_force is not None and in_force.lifecycle is Lifecycle.CLOSE:
            in_force = None
        weights: dict[Instrument, float] = {}
        if in_force is not None:
            for row in self._legs_of.get((key, in_force.session), []):
                if row.weight is not None:
                    weights[row.instrument] = row.weight
        positions, commissions = self._replay(key)
        filled = self._filled.get(key, {})
        legs = []
        unrealized = []
        stale = False
        for instrument in [*weights, *sorted(i for i in positions if i not in weights)]:
            # The filled quantity is Order management's one count (ADR 0003); the replay
            # of the same allocations gives the average entry price and realized PnL.
            quantity = filled.get(instrument, 0)
            position = positions.get(instrument, FLAT)
            if quantity != 0:
                mark = marks.get(instrument)
                if mark is None:
                    raise OrderManagementError(
                        f"intent {key} holds {quantity} {instrument} without a mark"
                    )
                unrealized.append(unrealized_pnl(position, mark.price))
                stale = stale or mark.stale
            legs.append(
                IntentBookLeg(
                    instrument=instrument,
                    weight=weights.get(instrument),
                    filled_quantity=quantity,
                    average_entry_price=position.average_entry_price,
                    realized_pnl=position.realized_pnl,
                    commission=commissions.get(instrument, exact_sum()),
                )
            )
        pnl = exact_sum(
            *(leg.realized_pnl for leg in legs),
            *unrealized,
            *(-leg.commission for leg in legs),
        )
        return IntentBookEntry(
            intent_id=key[1],
            strategy_reference=records[0].strategy_reference,
            status=status,
            open_session=records[0].session,
            strength=None if in_force is None else in_force.strength,
            legs=tuple(legs),
            intent_pnl=IntentPnl(pnl, stale),
        )

    def _replay(
        self, key: IntentKey
    ) -> tuple[dict[Instrument, LegPosition], dict[Instrument, Decimal]]:
        """Each leg the intent ever filled, replayed in fill order, and its commission."""
        fills = []
        for order_id in self._orders_of.get(key, []):
            fill_id = self._fill_of_order.get(order_id)
            if fill_id is None:
                continue
            for allocation in self._entries[order_id].allocations:
                if (allocation.strategy_id, allocation.intent_id) == key:
                    fills.append((fill_id, allocation))
        positions: dict[Instrument, LegPosition] = {}
        commissions: dict[Instrument, Decimal] = {}
        for fill_id, allocation in sorted(fills, key=lambda f: f[0]):
            instrument = allocation.instrument
            positions[instrument] = apply_fill(
                positions.get(instrument, FLAT),
                allocation.quantity,
                self._fills[fill_id].fill_price,
            )
            # One market allocation per order until #61: its share is the whole commission.
            commissions[instrument] = exact_sum(
                commissions.get(instrument, exact_sum()), self._commission_of(fill_id)
            )
        return positions, commissions

    def feedback(self, strategy_id: str, previous: Session | None) -> Feedback:
        if previous is None:
            return ()
        result = []
        for record in self._records_on.get(previous, []):
            if record.strategy_id != strategy_id:
                continue
            key = (record.strategy_id, record.intent_id)
            outcomes: list[AllocationFeedback] = []
            for order_id in self._orders_of.get(key, []):
                entry = self._entries[order_id]
                if entry.order.decision_session != previous:
                    continue
                for allocation in entry.allocations:
                    if (allocation.strategy_id, allocation.intent_id) == key:
                        outcomes.append(self._outcome(order_id, allocation))
            result.append(
                RecordFeedback(record.intent_id, record.lifecycle, _fate(record), tuple(outcomes))
            )
        return tuple(result)

    def _outcome(self, order_id: int, allocation: Allocation) -> AllocationFeedback:
        fill_id = self._fill_of_order.get(order_id)
        if fill_id is not None:
            return Filled(
                allocation.instrument,
                AllocationKind.MARKET,
                allocation.quantity,
                self._fills[fill_id].fill_price,
                # One market allocation per order until #61: the whole commission.
                self._commission_of(fill_id),
            )
        expiry = self._expiries.get(order_id)
        if expiry is None:
            raise OrderManagementError(f"order {order_id} has neither a fill nor an expiry")
        return Expired(
            allocation.instrument, AllocationKind.MARKET, allocation.quantity, expiry.reason
        )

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
        for allocation in allocations:
            key = (allocation.strategy_id, allocation.intent_id)
            if key not in self._records_of:
                raise OrderManagementError(f"allocation of {key}, which has no audit record")
            self._orders_of.setdefault(key, []).append(order.order_id)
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
        for allocation in entry.allocations:
            filled = self._filled.setdefault((allocation.strategy_id, allocation.intent_id), {})
            quantity = filled.get(allocation.instrument, 0) + allocation.quantity
            if quantity:
                filled[allocation.instrument] = quantity
            else:
                del filled[allocation.instrument]
        return fill

    def record_commission(self, fill_id: int, commission: Decimal) -> None:
        # Only Order management's own invariants; scale and sign of the commission lines
        # are Portfolio accounting's (D11 on #60).
        fill = self._fills.get(fill_id)
        if fill is None:
            raise OrderManagementError(f"commission for unknown fill {fill_id}")
        if fill_id in self._commission:
            raise OrderManagementError(f"commission for fill {fill_id} is already attributed")
        if len(self._entries[fill.order_id].allocations) != 1:
            # Until #61 the order's single market allocation takes the whole commission
            # (constraint from #57); the pro-rata split is #61.
            raise OrderManagementError(f"order {fill.order_id}: the commission split is #61")
        self._commission[fill_id] = commission

    def _commission_of(self, fill_id: int) -> Decimal:
        """The one accessor of a fill's attributed commission: a fill without it must not
        reach the intent book, the feedback or the result tables (D1 on #60)."""
        commission = self._commission.get(fill_id)
        if commission is None:
            raise OrderManagementError(f"fill {fill_id} has no attributed commission")
        return commission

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

    def fate_counts(self, session: Session) -> Mapping[FateKind, int]:
        rows = [r for r in self._audit_records if r.session == session]
        return {kind: sum(r.fate is kind for r in rows) for kind in FateKind}

    def audit_records_table(self) -> tuple[AuditRecordRow, ...]:
        return tuple(self._audit_records)

    def audit_legs_table(self) -> tuple[AuditLegRow, ...]:
        return tuple(self._audit_legs)

    def allocations_table(self) -> tuple[AllocationRow, ...]:
        rows = []
        for order_id, entry in self._entries.items():
            fill_id = self._fill_of_order.get(order_id)
            expiry = self._expiries.get(order_id)
            for allocation in entry.allocations:
                if fill_id is not None:
                    fill = self._fills[fill_id]
                    fill_session: Session | None = fill.session
                    outcome, reason = AllocationOutcome.FILLED, None
                    price: Decimal | None = fill.fill_price
                    # One market allocation per order until #61: the whole commission.
                    share = self._commission_of(fill_id)
                elif expiry is not None:
                    fill_session, outcome = expiry.fill_session, AllocationOutcome.EXPIRED
                    reason, price, share = expiry.reason, None, Decimal("0.00")
                else:
                    raise OrderManagementError(f"order {order_id} has neither a fill nor an expiry")
                rows.append(
                    AllocationRow(
                        strategy_id=allocation.strategy_id,
                        intent_id=allocation.intent_id,
                        session=entry.order.decision_session,
                        instrument=allocation.instrument,
                        kind=AllocationKind.MARKET,
                        quantity=allocation.quantity,
                        order_id=order_id,
                        fill_session=fill_session,
                        outcome=outcome,
                        expiry_reason=reason,
                        price=price,
                        commission_share=share,
                    )
                )
        return tuple(rows)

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


def _fate(record: AuditRecordRow) -> Fate:
    """The fate of an audit record as the strategy's feedback type."""
    if record.fate is FateKind.PASSED:
        return Passed()
    assert record.reason is not None  # only a passed record has no reason (ADR 0006)
    if record.fate is FateKind.SCALED:
        assert record.factor is not None  # a scaled record has its factor (ADR 0006)
        return Scaled(record.factor, record.reason)
    if record.fate is FateKind.VETOED:
        return Vetoed(record.reason)
    return RejectedUnsizable(record.reason)
