"""The framework's trace sink of one strategy (ADR 0005, Trace; D1 to D4 and D10 on #41).

The recorder checks the strategy's declaration of trace kinds when it is built, before
the first step, and every record against its kind's schema, selected or not; each
failure fails the run. It keeps the records of the selected kinds in memory, in emission
order, until Run stores them after the run result (ADR 0006, Trace records). A sink per
session adds the session to each record.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType

from windtunnel.decision_pipeline.errors import DecisionPipelineError
from windtunnel.kernel import Session, TraceSchema, check_trace_kinds
from windtunnel.strategy_interface import TraceScalar

# One trace record as stored: `session`, `intent_id` and the kind's fields.
type TraceRow = Mapping[str, TraceScalar | None]


class TraceRecorder:
    """Checks and keeps the trace records of one strategy."""

    def __init__(
        self, strategy_id: str, trace_kinds: Mapping[str, TraceSchema], selection: frozenset[str]
    ) -> None:
        try:
            check_trace_kinds(trace_kinds)
        except ValueError as error:
            raise DecisionPipelineError(
                f"strategy {strategy_id!r} declares invalid trace kinds: {error}"
            ) from error
        self._strategy_id = strategy_id
        self._kinds = {kind: MappingProxyType(dict(schema)) for kind, schema in trace_kinds.items()}
        # Run refuses a selected kind the strategy does not declare before the first step.
        self._rows: dict[str, list[TraceRow]] = {kind: [] for kind in sorted(selection)}

    def sink(self, session: Session) -> SessionTraceSink:
        """The trace sink of `session`, for its refit and decision contexts."""
        return SessionTraceSink(self, session)

    def records(self) -> Mapping[str, tuple[TraceSchema, Sequence[TraceRow]]]:
        """The selected kinds, sorted, each with its schema and its rows in emission order."""
        return {kind: (self._kinds[kind], tuple(rows)) for kind, rows in self._rows.items()}

    def record(
        self,
        session: Session,
        kind: str,
        values: Mapping[str, TraceScalar | None],
        intent_id: str | None,
    ) -> None:
        where = f"strategy {self._strategy_id!r}, trace kind {kind!r}, session {session}"
        schema = self._kinds.get(kind)
        if schema is None:
            raise DecisionPipelineError(f"{where}: the trace kind is not declared")
        if intent_id is not None and (not isinstance(intent_id, str) or not intent_id):
            raise DecisionPipelineError(
                f"{where}: intent ID must be None or a non-empty str, got {intent_id!r}"
            )
        if set(values) != set(schema):
            raise DecisionPipelineError(
                f"{where}: the fields must be exactly {sorted(schema)}, got {sorted(values)}"
            )
        for field, field_type in schema.items():
            value = values[field]
            if value is not None and not field_type.accepts(value):
                raise DecisionPipelineError(
                    f"{where}: field {field!r} must be None or of type {field_type}, got {value!r}"
                )
        rows = self._rows.get(kind)
        if rows is not None:
            rows.append(
                {"session": session, "intent_id": intent_id, **{f: values[f] for f in schema}}
            )


class SessionTraceSink:
    """Implements `TraceSink` for one session of one strategy."""

    def __init__(self, recorder: TraceRecorder, session: Session) -> None:
        self._recorder = recorder
        self._session = session

    def record(
        self, kind: str, values: Mapping[str, TraceScalar | None], intent_id: str | None = None
    ) -> None:
        self._recorder.record(self._session, kind, values, intent_id)
