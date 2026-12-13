"""The entry conditions of the strategy library (glossary: Entry condition; #297), plain
library code a strategy calls (ADR 0005); not a component path.

A strategy's parameter `entry_conditions` is a non-empty array of tables, each with `kind`
and that kind's keys, all required. A new condition is a new kind, not a new key. The
kinds so far:

- `kind = "z_threshold"`: `entry_z`, a Decimal > 0 (a str in TOML). Passes iff
  `entry_z <= |z|` for the decision's z-score z; the spread is long iff z < 0. It is a
  test on a signal (glossary: Signal).

The array holds exactly one `z_threshold`, which gives the side and the threshold of the
`exit_z` check, and at most one condition of each kind, as `exits` refuses a second spec
of a kind. A strategy opens iff all its conditions pass: AND, without OR or nesting. Order
is array order, used for evaluation and for the trace records.

Every condition is evaluated, without short-circuit, at every decision that has an entry
z-score, and each writes a trace record of its own kind with its values, the `passed` flag
and the `fit_id` of the current `hedge` fit (ADR 0010), declared by the strategy only for
the kinds it is configured with. The registry `kind -> parser` is a module-level mapping,
not configurable and not a component path.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import ClassVar, Final

from windtunnel.kernel import (
    ParamValue,
    TraceFieldType,
    TraceSchema,
    check_param_keys,
    decimal_param,
)
from windtunnel.strategy_interface import TraceScalar

Z_THRESHOLD: Final = "z_threshold"
Z_THRESHOLD_SCHEMA: Final[TraceSchema] = {
    "fit_id": TraceFieldType.STR,
    "z_score": TraceFieldType.FLOAT,
    "entry_z": TraceFieldType.FLOAT,
    "passed": TraceFieldType.BOOL,
}
_Z_THRESHOLD_KEYS: Final = frozenset({"kind", "entry_z"})


@dataclass(frozen=True, slots=True)
class EntryInput:
    """What an entry condition may read at a decision with an entry z-score: the z-score
    of the decision session and the ID of the current `hedge` fit."""

    z_score: float
    fit_id: str


@dataclass(frozen=True, slots=True)
class Evaluated:
    """One condition's evaluation: its trace kind, whether it passed and its record."""

    kind: str
    passed: bool
    record: Mapping[str, TraceScalar | None]


@dataclass(frozen=True, slots=True)
class ZThreshold:
    """The entry condition `z_threshold` (glossary: Entry condition): the z-score reaches
    `entry_z` in absolute value."""

    kind: ClassVar[str] = Z_THRESHOLD

    entry_z: Decimal

    def normalized(self) -> Mapping[str, ParamValue]:
        """The condition in its normalized form, `kind` included."""
        return {"kind": self.kind, "entry_z": self.entry_z}

    def long(self, z: float) -> bool:
        """Whether the spread is long at z-score `z`: z < 0."""
        return z < 0

    def evaluate(self, entry: EntryInput) -> Evaluated:
        # Decimal on the left: Python compares it with a float exactly (#161).
        passed = self.entry_z <= abs(entry.z_score)
        return Evaluated(
            self.kind,
            passed,
            {
                "fit_id": entry.fit_id,
                "z_score": entry.z_score,
                "entry_z": float(self.entry_z),
                "passed": passed,
            },
        )


type EntryCondition = ZThreshold


def _z_threshold(spec: Mapping[str, ParamValue]) -> ZThreshold:
    check_param_keys(spec, _Z_THRESHOLD_KEYS)
    entry_z = decimal_param(spec["entry_z"], "entry_z")
    if not entry_z > 0:
        raise ValueError(f"entry_z must be > 0, got {spec['entry_z']!r}")
    return ZThreshold(entry_z)


# The registry: condition kind -> parser of its table.
_PARSERS: Final[Mapping[str, Callable[[Mapping[str, ParamValue]], EntryCondition]]] = {
    Z_THRESHOLD: _z_threshold,
}


def entry_conditions(value: ParamValue) -> tuple[EntryCondition, ...]:
    """The entry conditions of the parameter `entry_conditions`, in array order.

    Refuses with a `ValueError` a value that is not a non-empty array of tables, an
    unknown kind, an unknown or missing key, an invalid value, a second condition of a
    kind and a list without a `z_threshold`. A message about one condition is prefixed
    `entry_conditions[i]: `.
    """
    if not isinstance(value, tuple) or not value:
        raise ValueError(f"entry_conditions must be a non-empty array of tables, got {value!r}")
    conditions: list[EntryCondition] = []
    for i, spec in enumerate(value):
        try:
            parsed = _parse(spec)
            if any(c.kind == parsed.kind for c in conditions):
                raise ValueError(f"a second condition of kind {parsed.kind!r}")
        except ValueError as error:
            raise ValueError(f"entry_conditions[{i}]: {error}") from None
        conditions.append(parsed)
    if not any(isinstance(c, ZThreshold) for c in conditions):
        raise ValueError(f"entry_conditions needs one condition of kind {Z_THRESHOLD!r}")
    return tuple(conditions)


def _parse(spec: ParamValue) -> EntryCondition:
    if not isinstance(spec, Mapping):
        raise ValueError(f"an entry condition must be a table, got {spec!r}")
    kind = spec.get("kind")
    parser = _PARSERS.get(kind) if isinstance(kind, str) else None
    if parser is None:
        raise ValueError(f"kind must be one of {sorted(_PARSERS)}, got {kind!r}")
    return parser(spec)


def z_threshold(conditions: Sequence[EntryCondition]) -> ZThreshold:
    """The `z_threshold` of validated `conditions`."""
    return next(c for c in conditions if isinstance(c, ZThreshold))


def trace_kinds(conditions: Sequence[EntryCondition]) -> Mapping[str, TraceSchema]:
    """The trace kinds of the configured conditions, each with its schema."""
    return {c.kind: Z_THRESHOLD_SCHEMA for c in conditions}


@dataclass(frozen=True, slots=True)
class EntryEvaluation:
    """All conditions evaluated at a decision, in array order: the entry rule fires iff
    every one passed, on the side the `z_threshold` gives (`long`)."""

    long: bool
    results: tuple[Evaluated, ...]

    @property
    def fires(self) -> bool:
        return all(r.passed for r in self.results)

    @property
    def side(self) -> bool | None:
        """True for long spread, False for short, None if the entry rule does not fire."""
        return self.long if self.fires else None


def evaluate(conditions: Sequence[EntryCondition], entry: EntryInput) -> EntryEvaluation:
    """Every condition evaluated on `entry`, without short-circuit."""
    return EntryEvaluation(
        z_threshold(conditions).long(entry.z_score),
        tuple(c.evaluate(entry) for c in conditions),
    )
