"""Decision context (ADR 0005, Shape of a strategy). Stage 1 subset (#53).

The intent book and feedback are #60, the trace channel is #59.
"""

from __future__ import annotations

from dataclasses import dataclass

from windtunnel.kernel import Instrument, Session
from windtunnel.strategy_interface.data_view import DataView


@dataclass(frozen=True, slots=True)
class DecisionContext:
    """What `decide` receives at decision time."""

    session: Session
    universe: tuple[Instrument, ...]
    data_view: DataView
