"""The Engine interface every backend implements (ADR 0008, Engine and backend obligations)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from windtunnel.kernel import FillConvention, Order, PortfolioView, RunConfig, Session
from windtunnel.order_management import OrderManagement
from windtunnel.portfolio_accounting import PortfolioAccounting
from windtunnel.snapshot import Snapshot
from windtunnel.strategy_interface import DataView


class DecisionPipeline(Protocol):
    """What the Engine calls at decision time; it receives orders and knows no intents."""

    def refit(self, session: Session, data_view: DataView) -> None:
        """Call the strategy's refit on a refit session, with that session's data view."""
        ...

    def decide(
        self, session: Session, data_view: DataView, portfolio_view: PortfolioView
    ) -> Sequence[Order]:
        """Run strategy, Portfolio construction, Risk manager and netting for one session."""
        ...


class Engine(Protocol):
    """A backend behind its backend adapter, named by the run config's `backend` field."""

    @property
    def fill_conventions(self) -> frozenset[FillConvention]:
        """The fill conventions this backend supports; Run checks before the first step."""
        ...

    def run(
        self,
        config: RunConfig,
        snapshot: Snapshot,
        pipeline: DecisionPipeline,
        accounting: PortfolioAccounting,
        order_management: OrderManagement,
    ) -> None:
        """Drive the session loop over the period, meeting every obligation of ADR 0008."""
        ...
