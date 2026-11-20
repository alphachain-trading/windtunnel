"""Strategy protocol (ADR 0005, Shape of a strategy)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from windtunnel.strategy_interface.decision_context import DecisionContext
from windtunnel.strategy_interface.intent import Intent
from windtunnel.strategy_interface.price_basis import PriceBasis
from windtunnel.strategy_interface.refit_context import RefitContext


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

    def refit(self, ctx: RefitContext) -> None:
        """Recompute fitted state, or keep it, on a session the refit schedule picks.

        Called before that session's `decide`, never under the schedule `never`. Required
        of every strategy; one without fitted state implements it empty and states
        `refit_schedule = "never"` (decision A on #56).
        """
        ...

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        """The intents of this decision; an empty sequence is valid."""
        ...
