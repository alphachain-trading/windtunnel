"""Strategy protocol (ADR 0005, Shape of a strategy). `refit` is #56."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from windtunnel.strategy_interface.decision_context import DecisionContext
from windtunnel.strategy_interface.intent import Intent
from windtunnel.strategy_interface.price_basis import PriceBasis


class Strategy(Protocol):
    """A stateful strategy; Run builds a fresh instance per run (ADR 0005).

    Run constructs it as `Class(params)` from the run config entry; the class validates
    and normalizes its own parameters, with no defaults.
    """

    @property
    def price_basis(self) -> PriceBasis:
        """The price basis the strategy requires; checked by Run (#54)."""
        ...

    @property
    def min_history(self) -> int:
        """Minimum history in sessions, computed from the parameters; checked by Run (#54)."""
        ...

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        """The intents of this decision; an empty sequence is valid."""
        ...
