"""Strategies that break the refit contract (ADR 0005, Shape of a strategy; #56).

Both take no parameters and emit no intents, so tests can drive Run's and the decision
pipeline's refit guards.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from windtunnel.kernel import ParamValue
from windtunnel.strategy_interface import DecisionContext, Intent, PriceBasis, RefitContext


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

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        return ()


class WithoutRefit(_NoIntents):
    """Has no `refit` at all; Run must reject it whatever the refit schedule."""


class RefitReturnsIntents(_NoIntents):
    """Its `refit` returns a value, which a refit never does (ADR 0005)."""

    def refit(self, ctx: RefitContext) -> object:
        return ()
