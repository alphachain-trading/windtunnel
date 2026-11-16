"""Risk manager interface (ADR 0003, Responsibilities)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from windtunnel.decision_pipeline.portfolio_construction import Target
from windtunnel.kernel import Instrument, PortfolioView
from windtunnel.strategy_interface import DataView, Intent, IntentKey, Passed, Scaled, Vetoed


@dataclass(frozen=True, slots=True)
class ProposedOrder:
    """The proposed order of one intent (glossary: Proposed order) with its context.

    `quantities` is per leg the target minus the intent's filled quantity.
    """

    strategy_id: str
    intent: Intent
    target: Target
    quantities: Mapping[Instrument, int]


class RiskManager(Protocol):
    """Decides whether and at most how much, per intent as a whole.

    Run constructs it as `Class(params)` from the run config. The intent book is
    added by #60.
    """

    def review(
        self,
        proposed_orders: Sequence[ProposedOrder],
        data_view: DataView,
        portfolio_view: PortfolioView,
    ) -> Mapping[IntentKey, Passed | Scaled | Vetoed]:
        """One fate per `open` and non-reducing `update` (ADR 0003), keyed by intent.

        `proposed_orders` holds all proposed orders of the decision in ADR 0003
        processing order. The pipeline fails the run if the returned keys differ from
        the set of `open` and non-reducing `update` records.
        """
        ...
