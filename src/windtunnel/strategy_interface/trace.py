"""Trace sink (ADR 0005, Trace; D1 on #41)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Protocol

# The values a trace record may hold, one per `TraceFieldType`; a field may also be None.
type TraceScalar = bool | int | float | str | date


class TraceSink(Protocol):
    """Where a component writes its trace records, in `decide` and in `refit`.

    The framework adds the component and the session. The sink checks every record
    against its kind's schema, selected or not, and fails the run on a mismatch; the
    component does not see the trace selection, so its decisions cannot depend on it
    (ADR 0005, Trace).
    """

    def record(
        self, kind: str, values: Mapping[str, TraceScalar | None], intent_id: str | None = None
    ) -> None:
        """Write one trace record of the declared trace kind `kind`, optionally for one
        intent; `values` holds exactly the kind's fields."""
        ...
