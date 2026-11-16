"""The Portfolio construction and Risk manager interfaces (ADR 0003, Responsibilities)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Protocol

from windtunnel.decision_pipeline.proposals import (
    ProposedOrder,
    RejectedUnsizable,
    RiskDecision,
    StrategyRecord,
    Target,
)
from windtunnel.kernel import PortfolioView
from windtunnel.strategy_interface import DataView, IntentKey


class PortfolioConstruction(Protocol):
    """Decides how much; built by Run from its `Params` (constructor argument)."""

    def size(
        self,
        records: Sequence[StrategyRecord],
        data_view: DataView,
        portfolio_view: PortfolioView,
    ) -> Mapping[IntentKey, Target | RejectedUnsizable]:
        """One entry per `open` and `update` record; `close` records pass unsized."""
        ...


class RiskManager(Protocol):
    """Decides whether and at most how much; built by Run from its `Params`."""

    def review(
        self,
        proposed_orders: Sequence[ProposedOrder],
        data_view: DataView,
        portfolio_view: PortfolioView,
    ) -> Mapping[IntentKey, RiskDecision]:
        """Sees every proposed order of the decision; one entry per `open` and
        non-reducing `update`."""
        ...
