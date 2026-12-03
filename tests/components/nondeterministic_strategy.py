"""A deliberately non-deterministic strategy (ADR 0007, Test components; #64).

Its result depends on process state, not on its run config: every construction in a
process flips the direction of its one intent on AAA. Two runs of the same run config in
one process therefore have the same run ID and different results, which provokes a
fingerprint mismatch through Run.
"""

from __future__ import annotations

import itertools
from collections.abc import Mapping, Sequence

from windtunnel.kernel import Instrument, ParamValue, TraceFieldType, TraceSchema
from windtunnel.strategy_interface import (
    DecisionContext,
    Intent,
    Leg,
    OpenIntent,
    PriceBasis,
    RefitContext,
)

_constructions = itertools.count()


class NondeterministicStrategy:
    """Opens one intent on AAA at its first decision, long and short in turn; no parameters."""

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        if params:
            raise ValueError(f"NondeterministicStrategy takes no parameters, got {sorted(params)}")
        return {}

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        self.normalize_params(params)
        self._weight = 1.0 if next(_constructions) % 2 == 0 else -1.0
        self._opened = False

    @property
    def price_basis(self) -> PriceBasis:
        return PriceBasis.SPLIT_ADJUSTED

    @property
    def min_history(self) -> int:
        return 1

    @property
    def required_instruments(self) -> frozenset[Instrument]:
        """AAA, the instrument of its one leg."""
        return frozenset({Instrument("AAA")})

    @property
    def trace_kinds(self) -> Mapping[str, TraceSchema]:
        """`flip`: the weight of its intent, written at every decision (#41)."""
        return {"flip": {"weight": TraceFieldType.FLOAT}}

    def refit(self, ctx: RefitContext) -> None:
        """No fitted state."""

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        ctx.trace_sink.record("flip", {"weight": self._weight})
        if self._opened:
            return ()
        self._opened = True
        return (OpenIntent("flip", (Leg(Instrument("AAA"), self._weight),), 1.0, None),)
