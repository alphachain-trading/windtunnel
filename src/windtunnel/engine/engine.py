"""The Engine interface every backend implements (ADR 0008, Engine and backend obligations)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import ClassVar, Protocol

from windtunnel.kernel import (
    FillConvention,
    Instrument,
    MarkPrice,
    Order,
    PortfolioView,
    RunConfig,
    Session,
)
from windtunnel.order_management import OrderManagement
from windtunnel.portfolio_accounting import PortfolioAccounting
from windtunnel.snapshot import Snapshot
from windtunnel.strategy_interface import DataView


class DecisionPipeline(Protocol):
    """What the Engine calls at decision time; it receives orders and knows no intents."""

    def refit(self, session: Session, data_view: DataView) -> None:
        """Call the strategy's refit on a refit session of the period or at the first
        session of the period, with that session's data view."""
        ...

    def decide(
        self,
        session: Session,
        data_view: DataView,
        portfolio_view: PortfolioView,
        marks: Mapping[Instrument, MarkPrice],
    ) -> Sequence[Order]:
        """Run strategy, Portfolio construction, Risk manager and netting for one session.

        `marks` are the marks of step 2, the ones Portfolio accounting booked; the intent
        book values its legs with them (D2 on #60).
        """
        ...


class Engine(Protocol):
    """A backend behind its backend adapter, named by the run config's `backend` field."""

    # The fill conventions this backend supports, declared on the backend class so Run
    # can check them without constructing the backend, before the run ID (ADR 0008).
    fill_conventions: ClassVar[frozenset[FillConvention]]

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
