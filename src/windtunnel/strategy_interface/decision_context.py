"""Decision context (ADR 0005, Shape of a strategy)."""

from __future__ import annotations

from dataclasses import dataclass

from windtunnel.kernel import Instrument, Session
from windtunnel.strategy_interface.cost_estimate import CostEstimate
from windtunnel.strategy_interface.data_view import DataView
from windtunnel.strategy_interface.feedback import Feedback
from windtunnel.strategy_interface.intent_book import IntentBook
from windtunnel.strategy_interface.trace import TraceSink


@dataclass(frozen=True, slots=True)
class DecisionContext:
    """What `decide` receives at decision time.

    `intent_book` holds the strategy's own intents, settled (ADR 0005, Intent book);
    `feedback` the fates and allocation outcomes of its previous decision.

    `trace_sink` takes the strategy's trace records of this session (ADR 0005, Trace).

    `cost_estimate` prices the round trip of the legs of an `open` the strategy might
    emit, sized against an empty portfolio (no positions, the run's initial capital as
    cash) and an empty intent book; it is computed only when called and never exposes the
    portfolio view.
    """

    session: Session
    universe: tuple[Instrument, ...]
    data_view: DataView
    intent_book: IntentBook
    feedback: Feedback
    trace_sink: TraceSink
    cost_estimate: CostEstimate
