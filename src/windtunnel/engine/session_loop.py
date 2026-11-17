"""The reference session loop (ADR 0001, Step order; ADR 0008, Engine row).

Stage 1 subset (#53): refit schedule `never` (checked by Run); a missing price at the
fill slot or a fill slot after the period end fails the run (#55).
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from decimal import Decimal

from windtunnel.engine.data_view import data_view, load_market_data
from windtunnel.engine.engine import DecisionPipeline
from windtunnel.engine.reference_price import fill_slot, reference_price
from windtunnel.kernel import FillSlot, Order, RunConfig, Session, price_from_float
from windtunnel.order_management import OrderManagement
from windtunnel.portfolio_accounting import PortfolioAccounting
from windtunnel.snapshot import Snapshot
from windtunnel.strategy_interface import BarField

# A backend's fill price of an order from its reference price; slippage is #57.
type FillPrice = Callable[[Order, Decimal], Decimal]

_logger = logging.getLogger(__name__)


class SessionLoopError(RuntimeError):
    """The session loop cannot continue; the run fails."""


def reference_session_loop(
    config: RunConfig,
    snapshot: Snapshot,
    pipeline: DecisionPipeline,
    accounting: PortfolioAccounting,
    order_management: OrderManagement,
    fill_price: FillPrice,
) -> None:
    """Run the four steps of ADR 0001 per session, then the final step.

    Each queued order fills completely at its fill slot at `fill_price(order, reference
    price)`. A missing price at the fill slot or a fill slot after the period end fails
    the run until #55.
    """
    market_data = load_market_data(
        snapshot, config.instruments, config.history_start, config.period_end
    )
    sessions = market_data.sessions
    for name in ("history_start", "period_start", "period_end"):
        if getattr(config, name) not in sessions:
            raise SessionLoopError(f"{name} {getattr(config, name)} is not a snapshot session")
    period = [s for s in sessions if s >= config.period_start]
    queued: list[tuple[Order, FillSlot]] = []
    for session in period:
        view = data_view(market_data, session)
        # Step 1: book the fills whose fill slot lies in or before this session.
        due = [(order, slot) for order, slot in queued if slot.session <= session]
        queued = [(order, slot) for order, slot in queued if slot.session > session]
        fills = 0
        for order, slot in due:
            reference = reference_price(order.instrument, slot, view)
            if reference is None:
                raise SessionLoopError(
                    f"order {order.order_id}: no {slot.price_field} for {order.instrument} at "
                    f"{slot.session}; expiry is #55"
                )
            fill = order_management.record_fill(
                order.order_id,
                slot.session,
                slot.price_field,
                order.quantity,
                reference,
                fill_price(order, reference),
            )
            accounting.book_fill(fill)
            fills += 1
        # Step 2: mark-to-market at close t.
        closes = view.bars(BarField.CLOSE, lookback=1)[-1]
        marks = {
            instrument: price_from_float(float(close))
            for instrument, close in zip(view.instruments, closes, strict=True)
            if not math.isnan(close)
        }
        accounting.mark_to_market(session, marks)
        # Step 3: the decision pipeline (refit schedule `never`, so no refit).
        orders = pipeline.decide(session, view, accounting.portfolio_view())
        # Step 4: queue the orders at their fill slots.
        for order in orders:
            order_slot = fill_slot(session, config.fill_convention, sessions)
            if order_slot is None:
                raise SessionLoopError(
                    f"order {order.order_id} from {session}: fill slot after the period end; "
                    "expiry is #55"
                )
            queued.append((order, order_slot))
        _log_session_summary(session, len(orders), fills, accounting)
    if queued:
        # The final step books remaining fills; only (0, close) leaves any (#55).
        raise SessionLoopError(f"orders left after the final session: {[o for o, _ in queued]}")


def _log_session_summary(
    session: Session, orders: int, fills: int, accounting: PortfolioAccounting
) -> None:
    # The one log call per session (#83): what this session booked. Statuses and fates
    # of later issues (#55, #59) join this summary, not new log calls.
    portfolio = accounting.portfolio_view()
    _logger.info(
        "session %s: %d orders placed, %d fills, cash %s, %d positions",
        session,
        orders,
        fills,
        portfolio.cash,
        len(portfolio.positions),
    )
