"""The native backend (ADR 0009)."""

from __future__ import annotations

from windtunnel.engine import DataViews, DecisionPipeline
from windtunnel.kernel import FillConvention, Session
from windtunnel.order_management import OrderManagement
from windtunnel.portfolio_accounting import PortfolioAccounting


class NativeBackend:
    """Runs the reference loop: one complete fill per order at the reference price, no own
    rejections, zero commission. Stage 1 (#53) declares (1, open) only."""

    @property
    def fill_conventions(self) -> frozenset[FillConvention]:
        raise NotImplementedError

    def run(
        self,
        *,
        sessions: tuple[Session, ...],
        period_end: Session,
        fill_convention: FillConvention,
        data_views: DataViews,
        pipeline: DecisionPipeline,
        portfolio_accounting: PortfolioAccounting,
        order_management: OrderManagement,
    ) -> None:
        raise NotImplementedError
