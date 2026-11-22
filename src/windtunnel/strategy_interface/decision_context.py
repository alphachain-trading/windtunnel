"""Decision context (ADR 0005, Shape of a strategy)."""

from __future__ import annotations

from dataclasses import dataclass

from windtunnel.kernel import Instrument, Session
from windtunnel.strategy_interface.data_view import DataView
from windtunnel.strategy_interface.feedback import Feedback
from windtunnel.strategy_interface.intent_book import IntentBook
from windtunnel.strategy_interface.trace import TraceSink


@dataclass(frozen=True, slots=True)
class DecisionContext:
    """What `decide` receives at decision time.

    `intent_book` holds the strategy's own intents, settled (ADR 0005, Intent book);
    `feedback` the fates and allocation outcomes of its previous decision.

    `trace_sink` takes the strategy's trace records; `trace_enabled` only lets a strategy
    skip expensive diagnostics. In Stage 1 the sink is a no-op and the flag is false.
    """

    session: Session
    universe: tuple[Instrument, ...]
    data_view: DataView
    intent_book: IntentBook
    feedback: Feedback
    trace_sink: TraceSink
    trace_enabled: bool
