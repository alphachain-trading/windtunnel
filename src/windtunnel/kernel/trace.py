"""Trace kinds and their schemas (ADR 0005, Trace; D1, D2, D3, D10 on #41).

A component declares its trace kinds, each with a schema: its fields in order, each with
a `TraceFieldType`. The types live in the kernel because the strategy interface declares
them and Persistence maps them to columns (ADR 0006, Trace records).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import date, datetime
from enum import StrEnum
from typing import Final

# The pattern of strategy IDs: a kind names a directory and a field a column (D2 on #41).
from windtunnel.kernel.run_config import _STRATEGY_ID as _NAME

# Reserved for the columns the framework adds to every trace record (ADR 0005, Trace).
_RESERVED_FIELDS: Final = frozenset({"session", "intent_id"})

# The range of the `int64` column of an `int` field (D10 on #41).
_INT64_MIN: Final = -(2**63)
_INT64_MAX: Final = 2**63 - 1


class TraceFieldType(StrEnum):
    """The type of a trace field; a value is None or of the type, strictly (D3 on #41)."""

    BOOL = "bool"
    INT = "int"
    FLOAT = "float"
    STR = "str"
    SESSION = "session"

    def accepts(self, value: object) -> bool:
        """Whether a non-None `value` is of this type.

        `int` refuses a bool and anything outside int64; `float` accepts only a finite
        `float` (a NumPy float64 is one), never an int; `session` only a date, not a
        datetime.
        """
        match self:
            case TraceFieldType.BOOL:
                return isinstance(value, bool)
            case TraceFieldType.INT:
                return (
                    isinstance(value, int)
                    and not isinstance(value, bool)
                    and _INT64_MIN <= value <= _INT64_MAX
                )
            case TraceFieldType.FLOAT:
                return isinstance(value, float) and math.isfinite(value)
            case TraceFieldType.STR:
                return isinstance(value, str)
            case TraceFieldType.SESSION:
                return isinstance(value, date) and not isinstance(value, datetime)


# The fields of one trace kind in declared order, each with its type.
type TraceSchema = Mapping[str, TraceFieldType]


def check_trace_kinds(kinds: Mapping[str, TraceSchema]) -> None:
    """Refuse a declaration of trace kinds with `ValueError` (D2 on #41).

    Kind and field names match `[a-z][a-z0-9_]*`; the field names `session` and
    `intent_id` are reserved; every field type is a `TraceFieldType`.
    """
    for kind, schema in kinds.items():
        if not _NAME.fullmatch(kind):
            raise ValueError(f"trace kind name must match [a-z][a-z0-9_]*, got {kind!r}")
        for field, field_type in schema.items():
            if not _NAME.fullmatch(field):
                raise ValueError(
                    f"trace kind {kind!r}: field name must match [a-z][a-z0-9_]*, got {field!r}"
                )
            if field in _RESERVED_FIELDS:
                raise ValueError(f"trace kind {kind!r}: the field name {field!r} is reserved")
            if not isinstance(field_type, TraceFieldType):
                raise ValueError(
                    f"trace kind {kind!r}: field {field!r} has type {field_type!r}, "
                    "not a TraceFieldType"
                )
