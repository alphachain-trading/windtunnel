"""The reference session loop (ADR 0001, Step order; ADR 0008, Engine row)."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal

from windtunnel.engine.engine import DecisionPipeline
from windtunnel.kernel import Order, RunConfig
from windtunnel.order_management import OrderManagement
from windtunnel.portfolio_accounting import PortfolioAccounting
from windtunnel.snapshot import Snapshot

# A backend's fill price of an order from its reference price; slippage is #57.
type FillPrice = Callable[[Order, Decimal], Decimal]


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
    raise NotImplementedError("#53: implemented in the Engine commit")
