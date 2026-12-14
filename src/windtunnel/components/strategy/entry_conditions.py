"""The entry conditions of the strategy library (glossary: Entry condition; #297), plain
library code a strategy calls (ADR 0005); not a component path.

A strategy's parameter `entry_conditions` is a non-empty array of tables, each with `kind`
and that kind's keys, all required. A new condition is a new kind, not a new key. The
kinds so far:

- `kind = "z_threshold"`: `entry_z`, a Decimal > 0 (a str in TOML). Passes iff
  `entry_z <= |z|` for the decision's z-score z; the spread is long iff z < 0. It is a
  test on a signal (glossary: Signal).
- `kind = "z_reversal"`: `min_decline`, a Decimal >= 0 (a str in TOML), in z units. Passes
  iff `min_decline < decline` with `decline = sign(z) * (z_prev - z)`, z the decision's
  z-score and z_prev the previous calendar session's z-score under the same (current)
  `hedge` fit, from that session's own window (ADR 0010; #304): the decline points toward
  the mean on the side being opened. `min_decline = 0` asks only that the z-score moved
  toward the mean. A crossing of the mean fails (z -3.0 to +2.5 gives -5.5; +3.0 to -2.5
  gives -5.5), and at z = 0 the decline is 0 (recorded as +0.0), so the condition fails. At
  a z-score at the mean up to rounding, the recorded decline and `passed` follow the sign of
  the residue; no entry can open there, since `z_threshold` is required with `entry_z` > 0.
  Without a z-score of the previous session it fails, with null `previous_z_score` and
  `decline`. It is a test on a signal (glossary: Signal).
- `kind = "cost_filter"`: `min_gain_cost_ratio`, a Decimal > 0, and `expected_holding_days`,
  an int >= 1 in calendar days (D2 on #297; not capped by an exit). Asks the cost estimate
  once per decision for the round trip of the legs the pair signal would open, held
  `expected_holding_days`, and passes iff
  `min_gain_cost_ratio * expected_cost < expected_gain`, with
  `expected_gain = gross_notional * |s - mean| / (1 + |beta|)` (s the decision session's
  spread, beta the `hedge` fit's hedge ratio; first order in log returns, currency) and
  `expected_cost` the round trip's commission, slippage and borrow (module `cost_model`,
  `round_trip_cost`; implementation shortfall, Perold 1988). `gain_cost_ratio` is
  `expected_gain / expected_cost`, null when the cost is 0; a zero-cost run then passes iff
  `expected_gain > 0`. An unsizable estimate fails the condition, with the reason in
  `unsizable_reason` and null gain, cost and ratio. It is no signal (glossary: Entry
  condition).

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
    int_param,
)
from windtunnel.strategy_interface import CostEstimate, Leg, RejectedUnsizable, TraceScalar

Z_THRESHOLD: Final = "z_threshold"
Z_THRESHOLD_SCHEMA: Final[TraceSchema] = {
    "fit_id": TraceFieldType.STR,
    "z_score": TraceFieldType.FLOAT,
    "entry_z": TraceFieldType.FLOAT,
    "passed": TraceFieldType.BOOL,
}
_Z_THRESHOLD_KEYS: Final = frozenset({"kind", "entry_z"})

Z_REVERSAL: Final = "z_reversal"
Z_REVERSAL_SCHEMA: Final[TraceSchema] = {
    "fit_id": TraceFieldType.STR,
    "z_score": TraceFieldType.FLOAT,
    "previous_z_score": TraceFieldType.FLOAT,
    "decline": TraceFieldType.FLOAT,
    "min_decline": TraceFieldType.FLOAT,
    "passed": TraceFieldType.BOOL,
}
_Z_REVERSAL_KEYS: Final = frozenset({"kind", "min_decline"})


COST_FILTER: Final = "cost_filter"
COST_FILTER_SCHEMA: Final[TraceSchema] = {
    "fit_id": TraceFieldType.STR,
    "expected_gain": TraceFieldType.FLOAT,
    "expected_cost": TraceFieldType.FLOAT,
    "gain_cost_ratio": TraceFieldType.FLOAT,
    "unsizable_reason": TraceFieldType.STR,
    "passed": TraceFieldType.BOOL,
}
_COST_FILTER_KEYS: Final = frozenset({"kind", "min_gain_cost_ratio", "expected_holding_days"})


@dataclass(frozen=True, slots=True)
class EntryInput:
    """What an entry condition may read at a decision with an entry z-score: the z-score
    of the decision session, that of the previous calendar session under the same fit (None
    if it has none), the spread value and the mean it used, the ID of the current
    `hedge` fit and its hedge ratio, the legs the pair signal would open (on the side of
    the z-score) and the cost estimate."""

    z_score: float
    previous_z_score: float | None
    spread: float
    mean: float
    fit_id: str
    hedge_ratio: float
    legs: tuple[Leg, ...]
    cost_estimate: CostEstimate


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
    schema: ClassVar[TraceSchema] = Z_THRESHOLD_SCHEMA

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


@dataclass(frozen=True, slots=True)
class ZReversal:
    """The entry condition `z_reversal` (glossary: Entry condition): the z-score moved toward
    the mean, on the side being opened, by more than `min_decline` since the previous calendar
    session, both z-scores under the current fit."""

    kind: ClassVar[str] = Z_REVERSAL
    schema: ClassVar[TraceSchema] = Z_REVERSAL_SCHEMA

    min_decline: Decimal

    def normalized(self) -> Mapping[str, ParamValue]:
        """The condition in its normalized form, `kind` included."""
        return {"kind": self.kind, "min_decline": self.min_decline}

    def evaluate(self, entry: EntryInput) -> Evaluated:
        previous = entry.previous_z_score
        z = entry.z_score
        # sign(z) * (z_prev - z): positive toward the mean on z's side, negative across it;
        # `+ 0.0` records an exact zero as +0.0, not -0.0.
        decline = None if previous is None else ((z > 0) - (z < 0)) * (previous - z) + 0.0
        # Decimal on the left: Python compares it with a float exactly (#161). Without a
        # previous z-score the condition fails.
        passed = decline is not None and self.min_decline < decline
        return Evaluated(
            self.kind,
            passed,
            {
                "fit_id": entry.fit_id,
                "z_score": entry.z_score,
                "previous_z_score": previous,
                "decline": decline,
                "min_decline": float(self.min_decline),
                "passed": passed,
            },
        )


@dataclass(frozen=True, slots=True)
class CostFilter:
    """The entry condition `cost_filter` (glossary: Entry condition): the expected gain
    exceeds `min_gain_cost_ratio` times the expected cost of the round trip."""

    kind: ClassVar[str] = COST_FILTER
    schema: ClassVar[TraceSchema] = COST_FILTER_SCHEMA

    min_gain_cost_ratio: Decimal
    expected_holding_days: int

    def normalized(self) -> Mapping[str, ParamValue]:
        """The condition in its normalized form, `kind` included."""
        return {
            "kind": self.kind,
            "min_gain_cost_ratio": self.min_gain_cost_ratio,
            "expected_holding_days": self.expected_holding_days,
        }

    def evaluate(self, entry: EntryInput) -> Evaluated:
        estimate = entry.cost_estimate.round_trip(entry.legs, self.expected_holding_days)
        if isinstance(estimate, RejectedUnsizable):
            return Evaluated(
                self.kind,
                False,
                {
                    "fit_id": entry.fit_id,
                    "expected_gain": None,
                    "expected_cost": None,
                    "gain_cost_ratio": None,
                    "unsizable_reason": estimate.reason,
                    "passed": False,
                },
            )
        # A float estimate booked nowhere, built from float features, not money (D11 on #297);
        # compared exactly with the Decimal side below (#161).
        gain = (
            float(estimate.gross_notional)
            * abs(entry.spread - entry.mean)
            / (1 + abs(entry.hedge_ratio))
        )
        cost = estimate.cost
        # Decimal on the left: Python compares it with a float exactly (#161).
        passed = self.min_gain_cost_ratio * cost < gain
        return Evaluated(
            self.kind,
            passed,
            {
                "fit_id": entry.fit_id,
                "expected_gain": gain,
                "expected_cost": float(cost),
                "gain_cost_ratio": None if cost == 0 else gain / float(cost),
                "unsizable_reason": None,
                "passed": passed,
            },
        )


type EntryCondition = ZThreshold | ZReversal | CostFilter


def _z_threshold(spec: Mapping[str, ParamValue]) -> ZThreshold:
    check_param_keys(spec, _Z_THRESHOLD_KEYS)
    entry_z = decimal_param(spec["entry_z"], "entry_z")
    if not entry_z > 0:
        raise ValueError(f"entry_z must be > 0, got {spec['entry_z']!r}")
    return ZThreshold(entry_z)


def _z_reversal(spec: Mapping[str, ParamValue]) -> ZReversal:
    check_param_keys(spec, _Z_REVERSAL_KEYS)
    min_decline = decimal_param(spec["min_decline"], "min_decline")
    if not min_decline >= 0:
        raise ValueError(f"min_decline must be >= 0, got {spec['min_decline']!r}")
    return ZReversal(min_decline)


def _cost_filter(spec: Mapping[str, ParamValue]) -> CostFilter:
    check_param_keys(spec, _COST_FILTER_KEYS)
    ratio = decimal_param(spec["min_gain_cost_ratio"], "min_gain_cost_ratio")
    if not ratio > 0:
        raise ValueError(f"min_gain_cost_ratio must be > 0, got {spec['min_gain_cost_ratio']!r}")
    days = int_param(spec["expected_holding_days"], "expected_holding_days")
    if days < 1:
        raise ValueError(f"expected_holding_days must be >= 1, got {days!r}")
    return CostFilter(ratio, days)


# The registry: condition kind -> parser of its table.
_PARSERS: Final[Mapping[str, Callable[[Mapping[str, ParamValue]], EntryCondition]]] = {
    Z_THRESHOLD: _z_threshold,
    Z_REVERSAL: _z_reversal,
    COST_FILTER: _cost_filter,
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
    return {c.kind: c.schema for c in conditions}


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
