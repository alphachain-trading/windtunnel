"""The in-memory Order management of one run (ADR 0003, Order management).

Stage 1 subset: one complete fill per order. Filled quantities and statuses are derived
here from allocation outcomes, crossed and market, and the audit trail (decision 2 on
#59, D11 on #61), so the pipeline and the intent book share one count. The commission
lines of each fill come from Portfolio accounting through the Engine (D1 on #60, D2 on
#61); the Engine triggers the settlement of internal crosses and supplies the reference
price (D1 on #61).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType

from windtunnel.kernel import (
    AllocationKind,
    AllocationOutcome,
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
    Lifecycle,
    MarkPrice,
    Order,
    OrderRow,
    OrderStatus,
    PriceField,
    Session,
)
from windtunnel.order_management.allocation import Allocation
from windtunnel.order_management.apportionment import commission_shares
from windtunnel.order_management.average_cost import (
    FLAT,
    LegPosition,
    apply_allocation,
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


@dataclass(frozen=True, slots=True)
class _CrossOutcome:
    """A settled cross: filled at the reference price, or expired (price None)."""

    fill_session: Session | None
    price: Decimal | None
    reason: ExpiryReason | None


@dataclass(frozen=True, slots=True)
class _Settled:
    """One settled allocation, crossed or market, with its outcome; `price` is None when
    it expired."""

    allocation: Allocation
    decision_session: Session
    kind: AllocationKind
    order_id: int | None
    fill_session: Session | None
    price: Decimal | None
    commission_share: Decimal
    reason: ExpiryReason | None


def _table_order(settled: _Settled) -> tuple[Session, Instrument, bool]:
    """Per decision and instrument, the crossed allocations before the market ones (D7 on
    #61); a stable sort keeps the processing order within each."""
    return (
        settled.decision_session,
        settled.allocation.instrument,
        (settled.kind is AllocationKind.MARKET),
    )


class InMemoryOrderManagement:
    """Implements `OrderManagement`. Order and fill IDs count up from 1 in creation order."""

    def __init__(self) -> None:
        self._entries: dict[int, _Entry] = {}
        self._fills: dict[int, Fill] = {}
        self._fill_of_order: dict[int, int] = {}
        # The commission shares of each fill, one per market allocation of its order in
        # processing order (D1 on #60, D2 on #61); read only through `_commission_of`.
        self._commission: dict[int, tuple[Decimal, ...]] = {}
        self._expiries: dict[int, _Expiry] = {}
        # The audit trail, and per intent its records in session order, its orders and
        # its nonzero filled quantities per leg.
        self._audit_records: list[AuditRecordRow] = []
        self._audit_legs: list[AuditLegRow] = []
        self._records_of: dict[IntentKey, list[AuditRecordRow]] = {}
        self._records_on: dict[Session, list[AuditRecordRow]] = {}
        self._legs_of: dict[tuple[IntentKey, Session], list[AuditLegRow]] = {}
        self._orders_of: dict[IntentKey, list[int]] = {}
        self._filled: dict[IntentKey, dict[Instrument, int]] = {}
        # Crossed allocations per (decision session, instrument), in processing order; the
        # outcome of each settled cross; the decisions whose crosses were settled; and per
        # intent the crosses it takes part in.
        self._crosses: dict[tuple[Session, Instrument], tuple[Allocation, ...]] = {}
        self._crosses_on: dict[Session, list[tuple[Session, Instrument]]] = {}
        self._cross_outcomes: dict[tuple[Session, Instrument], _CrossOutcome] = {}
        self._settled_decisions: set[Session] = set()
        self._crosses_of: dict[IntentKey, list[tuple[Session, Instrument]]] = {}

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
        # Crossed allocations count like market ones (D11 on #61); an unsettled one raises.
        settled = self._settled_of(key)
        if records[-1].lifecycle is Lifecycle.CLOSE and not self._filled.get(key):
            return IntentStatus.CLOSED
        if any(s.price is not None for s in settled):
            return IntentStatus.ACTIVE
        if not settled:
            # A passed `open` always has allocations (decision D4 on #59).
            raise OrderManagementError(f"intent {key} passed its open without allocations")
        return IntentStatus.EXPIRED

    def intent_book(
        self,
        strategy_id: str,
        previous: Session | None,
        marks: Mapping[Instrument, MarkPrice],
    ) -> IntentBook:
        book: dict[str, IntentBookEntry] = {}
        for key, records in self._records_of.items():
            if key[0] != strategy_id:
                continue
            status = self.intent_status(key)
            # Active intents, and final ones whose record was in the previous decision:
            # only the strategy's records change an intent in Stage 1 (D4 on #60).
            if status is IntentStatus.ACTIVE or records[-1].session == previous:
                assert status is not None  # the intent has records
                book[key[1]] = self._entry(key, status, marks)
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
        """Each leg the intent ever filled, replayed, and its commission.

        The filled allocations, crossed or market, are replayed in decision order, a
        crossed allocation before the market allocation of the same decision (D9 on #61).
        Per leg and decision there is at most one of each, so the order is fixed by data,
        not by the order in which the Engine settled them.
        """
        filled = [s for s in self._settled_of(key) if s.price is not None]
        positions: dict[Instrument, LegPosition] = {}
        commissions: dict[Instrument, Decimal] = {}
        for settled in sorted(
            filled, key=lambda s: (s.decision_session, s.kind is AllocationKind.MARKET)
        ):
            instrument = settled.allocation.instrument
            assert settled.price is not None  # filtered above
            positions[instrument] = apply_allocation(
                positions.get(instrument, FLAT), settled.allocation.quantity, settled.price
            )
            commissions[instrument] = exact_sum(
                commissions.get(instrument, exact_sum()), settled.commission_share
            )
        return positions, commissions

    def _settled_of(self, key: IntentKey, decision: Session | None = None) -> list[_Settled]:
        """The intent's allocations, crossed and market, with their outcomes, in table
        order; only those of `decision` if given. An unsettled one fails the run."""
        crossed = (
            settled
            for cross in self._crosses_of.get(key, [])
            if decision is None or cross[0] == decision
            for settled in self._crossed(cross)
            if (settled.allocation.strategy_id, settled.allocation.intent_id) == key
        )
        market = (
            settled
            for order_id in self._orders_of.get(key, [])
            if decision is None or self._entries[order_id].order.decision_session == decision
            for settled in self._market(order_id)
            if (settled.allocation.strategy_id, settled.allocation.intent_id) == key
        )
        return sorted([*crossed, *market], key=_table_order)

    def _settled_all(self) -> list[_Settled]:
        """Every allocation of the run with its outcome, in table order."""
        crossed = (s for cross in self._crosses for s in self._crossed(cross))
        market = (s for order_id in self._entries for s in self._market(order_id))
        return sorted([*crossed, *market], key=_table_order)

    def _crossed(self, cross: tuple[Session, Instrument]) -> Iterable[_Settled]:
        outcome = self._cross_outcomes.get(cross)
        if outcome is None:
            raise OrderManagementError(
                f"unsettled crossed allocations on {cross[1]} from the decision of {cross[0]}"
            )
        for allocation in self._crosses[cross]:
            yield _Settled(
                allocation=allocation,
                decision_session=cross[0],
                kind=AllocationKind.CROSSED,
                order_id=None,
                fill_session=outcome.fill_session,
                price=outcome.price,
                # Internal crosses carry no commission (ADR 0003).
                commission_share=Decimal("0.00"),
                reason=outcome.reason,
            )

    def _market(self, order_id: int) -> Iterable[_Settled]:
        entry = self._entries[order_id]
        fill_id = self._fill_of_order.get(order_id)
        expiry = self._expiries.get(order_id)
        if fill_id is None and expiry is None:
            raise OrderManagementError(f"unsettled order {order_id}: neither a fill nor an expiry")
        fill_session: Session | None
        price: Decimal | None
        reason: ExpiryReason | None
        if fill_id is not None:
            fill = self._fills[fill_id]
            fill_session, price, reason = fill.session, fill.fill_price, None
            shares = self._commission_of(fill_id)
        else:
            assert expiry is not None  # checked above
            fill_session, price, reason = expiry.fill_session, None, expiry.reason
            shares = (Decimal("0.00"),) * len(entry.allocations)
        for allocation, share in zip(entry.allocations, shares, strict=True):
            yield _Settled(
                allocation=allocation,
                decision_session=entry.order.decision_session,
                kind=AllocationKind.MARKET,
                order_id=order_id,
                fill_session=fill_session,
                price=price,
                commission_share=share,
                reason=reason,
            )

    def feedback(self, strategy_id: str, previous: Session | None) -> Feedback:
        if previous is None:
            return ()
        result = []
        for record in self._records_on.get(previous, []):
            if record.strategy_id != strategy_id:
                continue
            key = (record.strategy_id, record.intent_id)
            # By instrument, crossed before market (D7 on #61).
            outcomes = tuple(_outcome(s) for s in self._settled_of(key, previous))
            result.append(
                RecordFeedback(record.intent_id, record.lifecycle, _fate(record), outcomes)
            )
        return tuple(result)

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
        self._add_filled(entry.allocations)
        return fill

    def _add_filled(self, allocations: Iterable[Allocation]) -> None:
        for allocation in allocations:
            filled = self._filled.setdefault((allocation.strategy_id, allocation.intent_id), {})
            quantity = filled.get(allocation.instrument, 0) + allocation.quantity
            if quantity:
                filled[allocation.instrument] = quantity
            else:
                del filled[allocation.instrument]

    def record_crosses(
        self, decision_session: Session, instrument: Instrument, allocations: Sequence[Allocation]
    ) -> None:
        allocations = tuple(allocations)
        cross = (decision_session, instrument)
        if not allocations:
            raise OrderManagementError(f"a cross on {instrument} needs at least one allocation")
        if cross in self._crosses:
            raise OrderManagementError(
                f"crosses on {instrument} from the decision of {decision_session} recorded twice"
            )
        if decision_session in self._settled_decisions:
            raise OrderManagementError(
                f"cross on {instrument} recorded after the crosses of {decision_session} settled"
            )
        keys = [(a.strategy_id, a.intent_id) for a in allocations]
        if len(set(keys)) != len(keys):
            raise OrderManagementError(f"two crossed allocations of one intent on {instrument}")
        for allocation, key in zip(allocations, keys, strict=True):
            if allocation.instrument != instrument:
                raise OrderManagementError(
                    f"allocation on {allocation.instrument} recorded with a cross on {instrument}"
                )
            if allocation.quantity == 0:
                raise OrderManagementError(f"crossed allocation of {key} with quantity 0")
            if key not in self._records_of:
                raise OrderManagementError(f"allocation of {key}, which has no audit record")
        if sum(a.quantity for a in allocations) != 0:
            raise OrderManagementError(f"the crossed allocations on {instrument} do not offset")
        self._crosses[cross] = allocations
        self._crosses_on.setdefault(decision_session, []).append(cross)
        for key in keys:
            self._crosses_of.setdefault(key, []).append(cross)

    def settle_crosses(
        self,
        decision_session: Session,
        slot: FillSlot,
        reference_price: Callable[[Instrument], Decimal | None],
    ) -> None:
        for cross in self._start_settlement(decision_session):
            price = reference_price(cross[1])
            if price is None:
                outcome = _CrossOutcome(slot.session, None, ExpiryReason.MISSING_PRICE)
            else:
                outcome = _CrossOutcome(slot.session, price, None)
                self._add_filled(self._crosses[cross])
            self._cross_outcomes[cross] = outcome

    def expire_crosses(self, decision_session: Session) -> None:
        for cross in self._start_settlement(decision_session):
            self._cross_outcomes[cross] = _CrossOutcome(
                None, None, ExpiryReason.AFTER_END_OF_PERIOD
            )

    def _start_settlement(self, decision_session: Session) -> list[tuple[Session, Instrument]]:
        """The decision's crosses in instrument order; settling a decision twice fails."""
        if decision_session in self._settled_decisions:
            raise OrderManagementError(
                f"the crosses of the decision of {decision_session} are already settled"
            )
        self._settled_decisions.add(decision_session)
        return sorted(self._crosses_on.get(decision_session, []))

    def record_commission(self, fill_id: int, lines: Mapping[CostKind, Decimal]) -> None:
        # Only Order management's own invariants; scale and sign of the commission lines
        # are Portfolio accounting's (D11 on #60, D2 on #61).
        fill = self._fills.get(fill_id)
        if fill is None:
            raise OrderManagementError(f"commission for unknown fill {fill_id}")
        if fill_id in self._commission:
            raise OrderManagementError(f"commission for fill {fill_id} is already attributed")
        allocations = self._entries[fill.order_id].allocations
        self._commission[fill_id] = commission_shares(lines, [a.quantity for a in allocations])

    def _commission_of(self, fill_id: int) -> tuple[Decimal, ...]:
        """The one accessor of a fill's commission shares, one per market allocation of
        its order: a fill without them must not reach the intent book, the feedback or the
        result tables (D1 on #60)."""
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
        return tuple(
            AllocationRow(
                strategy_id=settled.allocation.strategy_id,
                intent_id=settled.allocation.intent_id,
                session=settled.decision_session,
                instrument=settled.allocation.instrument,
                kind=settled.kind,
                quantity=settled.allocation.quantity,
                order_id=settled.order_id,
                fill_session=settled.fill_session,
                outcome=AllocationOutcome.EXPIRED
                if settled.price is None
                else AllocationOutcome.FILLED,
                expiry_reason=settled.reason,
                price=settled.price,
                commission_share=settled.commission_share,
            )
            for settled in self._settled_all()
        )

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


def _outcome(settled: _Settled) -> AllocationFeedback:
    """The outcome of a settled allocation as the strategy's feedback type."""
    allocation = settled.allocation
    if settled.price is None:
        assert settled.reason is not None  # an expired allocation has its reason
        return Expired(allocation.instrument, settled.kind, allocation.quantity, settled.reason)
    return Filled(
        allocation.instrument,
        settled.kind,
        allocation.quantity,
        settled.price,
        settled.commission_share,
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
