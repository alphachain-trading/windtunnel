"""Trace sink (ADR 0005, Trace). Stage 1 has the no-op sink only; storage is #41."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol

# The scalars a trace record may hold (ADR 0005, Trace: a flat mapping of str to scalar).
type TraceScalar = bool | int | float | str


class TraceSink(Protocol):
    """Where a strategy writes its trace records at decision time.

    The framework adds the strategy ID and the session. Decisions must not depend on the
    sink or on `trace_enabled` (ADR 0005, Trace).
    """

    def record(self, values: Mapping[str, TraceScalar], intent_id: str | None = None) -> None:
        """Write one trace record, optionally for one intent."""
        ...


class NoOpTraceSink:
    """Implements `TraceSink` by discarding every record (Stage 1, ADR 0005)."""

    def record(self, values: Mapping[str, TraceScalar], intent_id: str | None = None) -> None:
        """Discard the record."""
