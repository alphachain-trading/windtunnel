"""The native backend (ADR 0009), on the reference session loop of `windtunnel.engine`."""

from __future__ import annotations

from decimal import Decimal
from typing import Final

from windtunnel.cost_model import Slippage
from windtunnel.engine import DecisionPipeline, SessionLoopError, reference_session_loop
from windtunnel.kernel import PRICE_QUANTUM, FillConvention, Order, PriceField, RunConfig
from windtunnel.order_management import OrderManagement
from windtunnel.portfolio_accounting import PortfolioAccounting
from windtunnel.snapshot import Snapshot

NAME: Final = "native"


class NativeBackend:
    """Implements `Engine`. One complete fill per order at the reference price after the
    run's slippage; commission zero; no own rejections. Declares all three fill
    conventions."""

    def __init__(self, slippage: Slippage) -> None:
        self._slippage = slippage

    @property
    def fill_conventions(self) -> frozenset[FillConvention]:
        return frozenset(
            {
                FillConvention(0, PriceField.CLOSE),
                FillConvention(1, PriceField.OPEN),
                FillConvention(1, PriceField.CLOSE),
            }
        )

    def run(
        self,
        config: RunConfig,
        snapshot: Snapshot,
        pipeline: DecisionPipeline,
        accounting: PortfolioAccounting,
        order_management: OrderManagement,
    ) -> None:
        reference_session_loop(
            config, snapshot, pipeline, accounting, order_management, self._fill_price
        )

    def _fill_price(self, order: Order, reference_price: Decimal) -> Decimal:
        """The slipped fill price; a price at another scale or better than the reference
        price fails the run (ADR 0008, slippage always adverse)."""
        price = self._slippage.fill_price(order.quantity, reference_price)
        if (
            not isinstance(price, Decimal)
            or not price.is_finite()
            or price != price.quantize(PRICE_QUANTUM)
        ):
            raise SessionLoopError(
                f"order {order.order_id}: slippage returned {price!r}, not a price at scale 6"
            )
        if price < reference_price if order.quantity > 0 else price > reference_price:
            side = "buy" if order.quantity > 0 else "sell"
            raise SessionLoopError(
                f"order {order.order_id}: slippage is not adverse: {side} at {price} "
                f"against the reference price {reference_price}"
            )
        return price
