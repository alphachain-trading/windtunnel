"""Strategies that write trace records (ADR 0005, Trace; #41).

`TracingStrategy` writes two trace kinds with every field type, None values and intent
IDs, one from `decide` and one from `refit`; its parameter `fault` breaks one record or
its declaration, so tests can drive the sink's checks through Run. `FlipTraceStrategy`
has a deterministic result and a trace that depends on process state, so a repeat run is
`reproduced` and its trace differs from the stored one. Neither emits intents.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import ClassVar, Final

from windtunnel.kernel import Instrument, ParamValue, TraceFieldType, TraceSchema
from windtunnel.strategy_interface import (
    DecisionContext,
    Intent,
    PriceBasis,
    RefitContext,
    TraceScalar,
)

DECISION: Final[TraceSchema] = {
    "seen": TraceFieldType.SESSION,
    "count": TraceFieldType.INT,
    "ratio": TraceFieldType.FLOAT,
    "flag": TraceFieldType.BOOL,
    "label": TraceFieldType.STR,
}
REFIT: Final[TraceSchema] = {"refits": TraceFieldType.INT}

# A fault in one record, at the second decision or refit, with the field it names.
RECORD_FAULTS: Final[Mapping[str, str]] = {
    "undeclared_kind": "kind",
    "missing_field": "label",
    "extra_field": "extra",
    "bool_as_int": "count",
    "str_as_int": "count",
    "int_beyond_int64": "count",
    "int_as_float": "ratio",
    "nan": "ratio",
    "inf": "ratio",
    "datetime_as_session": "seen",
    "empty_intent_id": "intent ID",
    "int_intent_id": "intent ID",
    "refit_bool_as_int": "refits",
}
# A fault in the declaration, with the name it breaks.
DECLARATION_FAULTS: Final[Mapping[str, str]] = {
    "reserved_session": "session",
    "reserved_intent_id": "intent_id",
    "invalid_kind_name": "Decision",
    "invalid_field_name": "2x",
    "untyped_field": "count",
}


class TracingStrategy:
    """Writes `decision` in every `decide` and `refit` in every `refit`.

    Parameter `fault`, required: `"none"`, a key of `RECORD_FAULTS` or a key of
    `DECLARATION_FAULTS`. The n-th decision writes `seen` = its session, `count` = n,
    `ratio` = n / 4, `flag` = n is even, `label` = `d<n>`, and the intent ID `i<n>` when
    n is even; the first writes None for `ratio` and `label`. The n-th refit writes
    `refits` = n; a record fault breaks the second refit or decision.
    """

    FAULTS: ClassVar[frozenset[str]] = frozenset({"none", *RECORD_FAULTS, *DECLARATION_FAULTS})

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        if set(params) != {"fault"} or params["fault"] not in cls.FAULTS:
            raise ValueError(f"{cls.__name__} takes 'fault' in {sorted(cls.FAULTS)}, got {params}")
        return dict(params)

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        self._fault = str(self.normalize_params(params)["fault"])
        self._decisions = 0
        self._refits = 0

    @property
    def price_basis(self) -> PriceBasis:
        return PriceBasis.SPLIT_ADJUSTED

    @property
    def min_history(self) -> int:
        return 1

    @property
    def required_instruments(self) -> frozenset[Instrument]:
        return frozenset()

    @property
    def trace_kinds(self) -> Mapping[str, TraceSchema]:
        decision = dict(DECISION)
        match self._fault:
            case "reserved_session" | "reserved_intent_id" | "invalid_field_name":
                decision[DECLARATION_FAULTS[self._fault]] = TraceFieldType.INT
            case "invalid_kind_name":
                return {"Decision": decision, "refit": REFIT}
            case "untyped_field":
                # A plain str, not the StrEnum member it equals.
                return {"decision": {**decision, "count": "int"}, "refit": REFIT}  # type: ignore[dict-item]  # the fault
        return {"decision": decision, "refit": REFIT}

    def refit(self, ctx: RefitContext) -> None:
        self._refits += 1
        broken = self._fault == "refit_bool_as_int" and self._refits == 2
        refits: TraceScalar = True if broken else self._refits
        ctx.trace_sink.record("refit", {"refits": refits})

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        self._decisions += 1
        n = self._decisions
        values: dict[str, TraceScalar | None] = {
            "seen": ctx.session,
            "count": n,
            "ratio": None if n == 1 else n / 4,
            "flag": n % 2 == 0,
            "label": None if n == 1 else f"d{n}",
        }
        intent_id = f"i{n}" if n % 2 == 0 else None
        kind = "decision"
        if n == 2:
            kind, intent_id = self._break(values, kind, intent_id)
        ctx.trace_sink.record(kind, values, intent_id)
        return ()

    def _break(
        self, values: dict[str, TraceScalar | None], kind: str, intent_id: str | None
    ) -> tuple[str, str | None]:
        match self._fault:
            case "undeclared_kind":
                kind = "other"
            case "missing_field":
                del values["label"]
            case "extra_field":
                values["extra"] = 1
            case "bool_as_int":
                values["count"] = True
            case "str_as_int":
                values["count"] = "2"
            case "int_beyond_int64":
                values["count"] = 2**63
            case "int_as_float":
                values["ratio"] = 1
            case "nan":
                values["ratio"] = math.nan
            case "inf":
                values["ratio"] = math.inf
            case "datetime_as_session":
                values["seen"] = datetime(2026, 3, 3)  # noqa: DTZ001  # the fault is the type
            case "empty_intent_id":
                intent_id = ""
            case "int_intent_id":
                intent_id = 2  # type: ignore[assignment]  # the fault
        return kind, intent_id


_constructions = itertools.count()


class FlipTraceStrategy:
    """Writes the trace kind `flip` with `construction`, the number of constructions of
    this class in the process before this one; no parameters, no intents."""

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        if params:
            raise ValueError(f"{cls.__name__} takes no parameters, got {sorted(params)}")
        return {}

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        self.normalize_params(params)
        self._construction = next(_constructions)

    @property
    def price_basis(self) -> PriceBasis:
        return PriceBasis.SPLIT_ADJUSTED

    @property
    def min_history(self) -> int:
        return 1

    @property
    def required_instruments(self) -> frozenset[Instrument]:
        return frozenset()

    @property
    def trace_kinds(self) -> Mapping[str, TraceSchema]:
        return {"flip": {"construction": TraceFieldType.INT}}

    def refit(self, ctx: RefitContext) -> None:
        """No fitted state."""

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        ctx.trace_sink.record("flip", {"construction": self._construction})
        return ()
