"""Portfolio construction interface (ADR 0003, Responsibilities)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from windtunnel.kernel import Instrument, PortfolioView
from windtunnel.strategy_interface import DataView, Intent, IntentKey, RejectedUnsizable


@dataclass(frozen=True, slots=True)
class Target:
    """The per-leg quantities sized from an intent (glossary: Target), signed shares."""

    quantities: Mapping[Instrument, int]


class PortfolioConstruction(Protocol):
    """Decides how much: the only place where quantities are created.

    Run constructs it as `Class(params)` from the run config. The intent book is
    added by #60.
    """

    def size(
        self,
        intents: Mapping[IntentKey, Intent],
        data_view: DataView,
        portfolio_view: PortfolioView,
    ) -> Mapping[IntentKey, Target | RejectedUnsizable]:
        """Size all records of one decision at once, in emission order.

        Returns exactly one entry per `open` (later also `update`): its target or a
        rejection with a reason. Taking the whole decision lets a model size across
        intents (ADR 0003, open points) without a signature change.
        """
        ...
