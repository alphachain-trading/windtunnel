"""The native backend (ADR 0009), on the reference session loop of `windtunnel.engine`."""

from __future__ import annotations

from decimal import Decimal
from typing import Final

from windtunnel.engine import DecisionPipeline, reference_session_loop
from windtunnel.kernel import FillConvention, Order, PriceField, RunConfig
from windtunnel.order_management import OrderManagement
from windtunnel.portfolio_accounting import PortfolioAccounting
from windtunnel.snapshot import Snapshot

NAME: Final = "native"


def _fill_at_reference_price(order: Order, reference_price: Decimal) -> Decimal:
    # No slippage until #57; the fill price before slippage is the reference price.
    return reference_price


class NativeBackend:
    """Implements `Engine`. One complete fill per order at the reference price; commission
    zero; no own rejections. Declares all three fill conventions."""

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
            config, snapshot, pipeline, accounting, order_management, _fill_at_reference_price
        )
