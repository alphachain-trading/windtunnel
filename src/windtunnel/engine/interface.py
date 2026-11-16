"""The Engine interface: what a backend implements and what it calls (ADR 0008)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from windtunnel.kernel import FillConvention, FillSlot, Order, PortfolioView, Session
from windtunnel.order_management import OrderManagement
from windtunnel.portfolio_accounting import PortfolioAccounting
from windtunnel.strategy_interface import DataView

type DataViews = Callable[[Session], DataView]
"""Returns the data view with its cutoff at a session; built by `data_views`."""


class DecisionPipeline(Protocol):
    """What the Engine calls at decision time; it receives orders, never intents."""

    def __call__(
        self,
        session: Session,
        data_view: DataView,
        portfolio_view: PortfolioView,
        fill_slot: FillSlot,
    ) -> list[Order]: ...


class Backend(Protocol):
    """An implementation of the Engine, named by the run config's `backend` field."""

    @property
    def fill_conventions(self) -> frozenset[FillConvention]:
        """The fill conventions this backend supports."""
        ...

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
        """Runs the ADR 0001 step order over `sessions` (the period)."""
        ...
