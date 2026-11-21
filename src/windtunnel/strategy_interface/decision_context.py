"""Decision context (ADR 0005, Shape of a strategy). Stage 1 subset (#53, #59).

The intent book and feedback are #60.
"""

from __future__ import annotations

from dataclasses import dataclass

from windtunnel.kernel import Instrument, Session
from windtunnel.strategy_interface.data_view import DataView
from windtunnel.strategy_interface.trace import TraceSink


@dataclass(frozen=True, slots=True)
class DecisionContext:
    """What `decide` receives at decision time.

    `trace_sink` takes the strategy's trace records; `trace_enabled` only lets a strategy
    skip expensive diagnostics. In Stage 1 the sink is a no-op and the flag is false.
    """

    session: Session
    universe: tuple[Instrument, ...]
    data_view: DataView
    trace_sink: TraceSink
    trace_enabled: bool
