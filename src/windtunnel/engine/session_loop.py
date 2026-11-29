"""The reference session loop (ADR 0001, Step order; ADR 0008, Engine row)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import partial
from typing import cast

from windtunnel.engine.data_view import data_view, load_market_data
from windtunnel.engine.dividend import ex_session_dividends
from windtunnel.engine.engine import DecisionPipeline
from windtunnel.engine.mark_price import mark_prices
from windtunnel.engine.reference_price import fill_slot, reference_price
from windtunnel.engine.refit_schedule import refit_calls
from windtunnel.kernel import (
    ExpiryReason,
    FillSlot,
    Instrument,
    MarkPrice,
    Order,
    RunConfig,
    Session,
)
from windtunnel.order_management import OrderManagement
from windtunnel.portfolio_accounting import PortfolioAccounting
from windtunnel.snapshot import Snapshot
from windtunnel.strategy_interface import DataView

# A backend's fill price of an order from its reference price, after its slippage.
type FillPrice = Callable[[Order, Decimal], Decimal]

_logger = logging.getLogger(__name__)


class SessionLoopError(RuntimeError):
    """The session loop cannot continue; the run fails."""


# A decision waiting for its fill slot, with its orders; the slot is None if it lies after
# the period end. Every decision is queued, also one without orders, whose allocations may
# all be crossed (D1 on #61).
type _Queued = tuple[Session, tuple[Order, ...], FillSlot | None]
type _Due = tuple[Session, tuple[Order, ...], FillSlot]


@dataclass(slots=True)
class _Counts:
    fills: int = 0
    expiries: int = 0


class _Settlement:
    """Settles queued decisions, their internal crosses through Order management and their
    orders, and closes the ledger rows in the right order.

    The ledger rows of a session are closed only once every fill with a fill session at
    or before it is booked, so a (0, close) fill of t booked in step 1 of t+1 lands in
    the rows of t (decision 1 on #55).
    """

    def __init__(
        self,
        accounting: PortfolioAccounting,
        order_management: OrderManagement,
        fill_price: FillPrice,
    ) -> None:
        self._accounting = accounting
        self._order_management = order_management
        self._fill_price = fill_price
        self.open: Session | None = None

    def mark(self, view: DataView) -> dict[Instrument, MarkPrice]:
        """Step 2: mark-to-market at the close of the view's last session, with the
        dividends whose ex-session it is (D2 on #58); returns the marks, computed once,
        for the decision pipeline (D2 on #60)."""
        session = view.sessions[-1]
        marks = mark_prices(view)
        self._accounting.mark_to_market(session, marks, ex_session_dividends(view))
        self.open = session
        return marks

    def close(self) -> None:
        if self.open is not None:
            self._accounting.close_ledger(self.open)
            self.open = None

    def settle(self, due: list[_Due], view: DataView, counts: _Counts) -> None:
        """Per due decision in slot order: settle its internal crosses at the reference
        price, then fill each of its orders at the fill slot, or expire it if the price is
        missing (D1 on #61)."""
        for decision_session, orders, slot in sorted(due, key=lambda q: q[2].session):
            if self.open is not None and slot.session > self.open:
                self.close()
            # Order management settles the decision's crosses; the Engine knows neither
            # intents nor crossed instruments and supplies only the reference price.
            self._order_management.settle_crosses(
                decision_session,
                slot,
                partial(reference_price, slot=slot, data_view=view),
            )
            for order in orders:
                self._settle_order(order, slot, view, counts)

    def _settle_order(self, order: Order, slot: FillSlot, view: DataView, counts: _Counts) -> None:
        """Fill the order at its fill slot, or expire it if the price is missing."""
        reference = reference_price(order.instrument, slot, view)
        if reference is None:
            self._order_management.record_expiry(
                order.order_id, slot.session, slot.price_field, ExpiryReason.MISSING_PRICE
            )
            counts.expiries += 1
            return
        fill = self._order_management.record_fill(
            order.order_id,
            slot.session,
            slot.price_field,
            order.quantity,
            reference,
            self._fill_price(order, reference),
        )
        # Portfolio accounting computes the commission lines, Order management splits
        # them onto the fill's market allocations (D1 on #60, D2 on #61).
        lines = self._accounting.book_fill(fill)
        self._order_management.record_commission(fill.fill_id, lines)
        counts.fills += 1


def _split(queued: list[_Queued], session: Session) -> tuple[list[_Due], list[_Queued]]:
    """The decisions due at or before `session`, and the rest."""
    due: list[_Due] = []
    rest: list[_Queued] = []
    for decision_session, orders, slot in queued:
        if slot is not None and slot.session <= session:
            due.append((decision_session, orders, slot))
        else:
            rest.append((decision_session, orders, slot))
    return due, rest


def reference_session_loop(
    config: RunConfig,
    snapshot: Snapshot,
    pipeline: DecisionPipeline,
    accounting: PortfolioAccounting,
    order_management: OrderManagement,
    fill_price: FillPrice,
) -> None:
    """Run the four steps of ADR 0001 per session of the period, then the final step.

    Each order fills completely at its fill slot at `fill_price(order, reference price)`,
    or expires unfilled: with "missing price" if the slot has no price, with "after end
    of period" if the slot lies after `period_end`. Fills go to Order management, which
    creates them, and then to Portfolio accounting, whose commission for the fill goes
    back to Order management; expiries only to Order management. Every decision is
    queued, also one without orders: in the same pass as its orders, Order management
    settles its internal crosses at the reference price this loop supplies, or expires
    them "after end of period" in the final step (D1 on #61).
    """
    market_data = load_market_data(
        snapshot, config.instruments, config.history_start, config.period_end
    )
    sessions = market_data.sessions
    # The refit schedule picks over the snapshot's whole calendar, not the period's
    # (decision 1 on #56); the loop steps only through the period, so it calls the refit
    # on the schedule's picks in the period and at the first session of the period (D1
    # on #96). The snapshot schema makes the column non-null (ADR 0002).
    calendar = cast("list[date]", snapshot.calendar.column("session").to_pylist())
    refits = refit_calls(
        config.strategies[0].refit_schedule,
        tuple(Session(s) for s in calendar),
        config.period_start,
    )
    settlement = _Settlement(accounting, order_management, fill_price)
    queued: list[_Queued] = []
    view: DataView | None = None
    for session in (s for s in sessions if s >= config.period_start):
        view = data_view(market_data, session)
        counts = _Counts()
        # Step 1: settle the decisions, crosses and orders, whose fill slot lies in or
        # before this session; a (0, close) slot of the previous session is booked here,
        # into its ledger rows.
        due, queued = _split(queued, session)
        settlement.settle(due, view, counts)
        settlement.close()
        # Step 2: mark-to-market at close t, with borrow and the dividends of ex-session t;
        # the ledger rows of t stay open.
        marks = settlement.mark(view)
        # Step 3: on a session in `refits` the refit, once, then the decision pipeline,
        # both with the same data view; the pipeline values the intent book with the
        # marks of step 2.
        if session in refits:
            pipeline.refit(session, view)
        orders = pipeline.decide(session, view, accounting.portfolio_view(), marks)
        # Step 4: queue the decision with its orders at its fill slot; None lies after the
        # period end.
        queued.append(
            (session, tuple(orders), fill_slot(session, config.fill_convention, sessions))
        )
        fates = _fates(session, order_management)
        _log_summary(f"session {session}", len(orders), counts, accounting, fates)
    # Run's preconditions make `period_start` a session, so the period has one at least.
    assert view is not None
    # Final step: book the remaining (0, close) fills of `period_end`, expire the crosses
    # and orders of the decisions whose fill slot lies after it, close the ledger rows of
    # `period_end`.
    counts = _Counts()
    due, after_end = _split(queued, config.period_end)
    settlement.settle(due, view, counts)
    for decision_session, orders_after_end, _ in after_end:
        order_management.expire_crosses(decision_session)
        for order in orders_after_end:
            order_management.record_expiry(
                order.order_id,
                None,
                config.fill_convention.price_field,
                ExpiryReason.AFTER_END_OF_PERIOD,
            )
            counts.expiries += 1
    settlement.close()
    _log_summary("final step", 0, counts, accounting)


def _log_summary(
    step: str,
    orders: int,
    counts: _Counts,
    accounting: PortfolioAccounting,
    fates: str = "",
) -> None:
    # The one log call per session (#83), plus one for the final step: what it booked
    # and, for a session, the fates of its decision (D7 on #59).
    portfolio = accounting.portfolio_view()
    _logger.info(
        "%s: %d orders placed, %d fills, %d expiries, cash %s, %d positions%s",
        step,
        orders,
        counts.fills,
        counts.expiries,
        portfolio.cash,
        len(portfolio.positions),
        fates,
    )


def _fates(session: Session, order_management: OrderManagement) -> str:
    counts = order_management.fate_counts(session)
    return "; fates " + ", ".join(f"{kind} {n}" for kind, n in counts.items())
