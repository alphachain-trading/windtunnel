"""The decision pipeline that Run assembles and the Engine calls (ADR 0003, Pipeline)."""

from __future__ import annotations

from collections.abc import Sequence

from windtunnel.decision_pipeline.interfaces import PortfolioConstruction, RiskManager
from windtunnel.kernel import FillSlot, Instrument, Order, PortfolioView, Session
from windtunnel.order_management import OrderManagement
from windtunnel.strategy_interface import DataView, Strategy


class DecisionPipeline:
    """Strategy → Portfolio construction → Risk manager → netting → orders.

    Satisfies `windtunnel.engine.DecisionPipeline` structurally.
    """

    def __init__(
        self,
        strategies: Sequence[tuple[str, Strategy]],
        universe: tuple[Instrument, ...],
        portfolio_construction: PortfolioConstruction,
        risk_manager: RiskManager,
        order_management: OrderManagement,
    ) -> None:
        raise NotImplementedError

    def __call__(
        self,
        session: Session,
        data_view: DataView,
        portfolio_view: PortfolioView,
        fill_slot: FillSlot,
    ) -> list[Order]:
        raise NotImplementedError
