"""Strategies that break the refit or the intent contract (ADR 0005; #56, #59).

The refit breakers take no parameters and emit no intents, so tests can drive Run's and
the decision pipeline's refit guards. `NonFiniteStrategy` emits a non-finite weight or
strength, which no run config can carry (it refuses non-finite parameters);
`InvalidExitReasonStrategy` a `close` with an exit reason that is not a non-empty str
(#224; D13 on #220).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Final

from windtunnel.kernel import Instrument, ParamValue, TraceSchema
from windtunnel.strategy_interface import (
    CloseIntent,
    DecisionContext,
    Intent,
    Leg,
    OpenIntent,
    PriceBasis,
    RefitContext,
    UpdateIntent,
)


class _NoIntents:
    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        if params:
            raise ValueError(f"{cls.__name__} takes no parameters, got {sorted(params)}")
        return {}

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        self.normalize_params(params)

    @property
    def price_basis(self) -> PriceBasis:
        return PriceBasis.SPLIT_ADJUSTED

    @property
    def min_history(self) -> int:
        return 1

    @property
    def required_instruments(self) -> frozenset[Instrument]:
        """None; `NonFiniteStrategy` needs AAA."""
        return frozenset()

    @property
    def trace_kinds(self) -> Mapping[str, TraceSchema]:
        """None."""
        return {}

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        return ()


class WithoutRefit(_NoIntents):
    """Has no `refit` at all; Run must reject it whatever the refit schedule."""


class RefitReturnsIntents(_NoIntents):
    """Its `refit` returns a value, which a refit never does (ADR 0005)."""

    def refit(self, ctx: RefitContext) -> object:
        return ()


class NonFiniteStrategy(_NoIntents):
    """Opens "x" on AAA at its first decision and breaks the intent contract by `fault`.

    Parameter `fault`, required, `<lifecycle>-<field>-<value>` with lifecycle `open` or
    `update`, field `weight` or `strength` and value `nan` or `inf`: an `open` fault
    puts the value into the open; an `update` fault opens validly and puts the value into
    an update of "x" at the second decision.
    """

    FAULTS: Final = frozenset(
        f"{lifecycle}-{field}-{value}"
        for lifecycle in ("open", "update")
        for field in ("weight", "strength")
        for value in ("nan", "inf")
    )

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        if set(params) != {"fault"} or params["fault"] not in cls.FAULTS:
            raise ValueError(f"{cls.__name__} takes 'fault' in {sorted(cls.FAULTS)}, got {params}")
        return dict(params)

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        lifecycle, self._field, value = str(self.normalize_params(params)["fault"]).split("-")
        self._value = float(value)
        self._in_update = lifecycle == "update"
        self._decisions = 0

    @property
    def required_instruments(self) -> frozenset[Instrument]:
        """AAA, the instrument of its one leg."""
        return frozenset({Instrument("AAA")})

    def refit(self, ctx: RefitContext) -> None:
        """No fitted state."""

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        self._decisions += 1
        broken = self._decisions == (2 if self._in_update else 1)
        weight = self._value if broken and self._field == "weight" else 1.0
        strength = self._value if broken and self._field == "strength" else 1.0
        legs = (Leg(Instrument("AAA"), weight),)
        if self._decisions == 1:
            return (OpenIntent("x", legs, strength, None),)
        if self._decisions == 2 and self._in_update:
            return (UpdateIntent("x", legs, strength),)
        return ()


class InvalidExitReasonStrategy(_NoIntents):
    """Opens "x" on AAA at its first decision and closes it at the second with the exit
    reason of `fault`, required: `none` (None), `empty` ("") or `int` (1, truthy but not a
    str)."""

    FAULTS: Final = {"none": None, "empty": "", "int": 1}

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        if set(params) != {"fault"} or params["fault"] not in cls.FAULTS:
            raise ValueError(f"{cls.__name__} takes 'fault' in {sorted(cls.FAULTS)}, got {params}")
        return dict(params)

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        self._exit_reason = self.FAULTS[str(self.normalize_params(params)["fault"])]
        self._decisions = 0

    @property
    def required_instruments(self) -> frozenset[Instrument]:
        """AAA, the instrument of its one leg."""
        return frozenset({Instrument("AAA")})

    def refit(self, ctx: RefitContext) -> None:
        """No fitted state."""

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        self._decisions += 1
        if self._decisions == 1:
            return (OpenIntent("x", (Leg(Instrument("AAA"), 1.0),), 1.0, None),)
        if self._decisions == 2:
            # The invalid value a type checker would refuse is the point of this strategy.
            return (CloseIntent("x", self._exit_reason),)  # type: ignore[arg-type]  # fault
        return ()
