"""Refit context (ADR 0005, Shape of a strategy)."""

from __future__ import annotations

from dataclasses import dataclass

from windtunnel.kernel import Instrument, Session
from windtunnel.strategy_interface.data_view import DataView
from windtunnel.strategy_interface.trace import TraceSink


@dataclass(frozen=True, slots=True)
class RefitContext:
    """What `refit` receives on a session the refit schedule picks or at the first
    session of the period.

    The same data view as that session's `decide`; no intent book and no feedback
    (ADR 0001, Refit schedule). `trace_sink` takes the strategy's trace records of this
    session (ADR 0005, Trace).
    """

    session: Session
    universe: tuple[Instrument, ...]
    data_view: DataView
    trace_sink: TraceSink
