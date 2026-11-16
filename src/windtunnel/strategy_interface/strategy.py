"""The Strategy protocol (ADR 0005, Shape of a strategy)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from windtunnel.kernel import Instrument, PriceBasis, Session
from windtunnel.strategy_interface.data_view import DataView
from windtunnel.strategy_interface.intents import Intent


@dataclass(frozen=True, slots=True)
class DecisionContext:
    """What `decide` receives. #60 adds the intent book and feedback, #59 the trace sink."""

    session: Session
    universe: tuple[Instrument, ...]
    data_view: DataView


class Strategy(Protocol):
    """A stateful strategy, built by Run from its `Params` (constructor argument).

    #56 adds `refit`.
    """

    @property
    def price_basis(self) -> PriceBasis: ...

    @property
    def min_history(self) -> int:
        """Calendar sessions of history the strategy needs before `period_start`."""
        ...

    def decide(self, ctx: DecisionContext) -> list[Intent]: ...
