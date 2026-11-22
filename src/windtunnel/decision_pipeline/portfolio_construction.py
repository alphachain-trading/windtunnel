"""Portfolio construction interface (ADR 0003, Responsibilities)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Protocol

from windtunnel.kernel import Instrument, ParamValue, PortfolioView
from windtunnel.strategy_interface import (
    DataView,
    IntentKey,
    OpenIntent,
    RejectedUnsizable,
    UpdateIntent,
)


@dataclass(frozen=True, slots=True)
class Target:
    """The per-leg quantities sized from an intent (glossary: Target), signed shares.

    Read-only, so no later step (e.g. a Risk manager) can enlarge it.
    """

    quantities: Mapping[Instrument, int]

    def __post_init__(self) -> None:
        object.__setattr__(self, "quantities", MappingProxyType(dict(self.quantities)))


class PortfolioConstruction(Protocol):
    """Decides how much: the only place where quantities are created.

    Run constructs it as `Class(normalized params)` from the run config. The intent book is
    added by #60.
    """

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        """The normalized form of `params` (ADR 0004, Canonical form; decision 2 on #62).

        Pure and idempotent, needs no instance: Run calls it on the class before the run
        config ID is computed and constructs the component from its result. No defaults;
        unknown or missing keys and invalid values raise `ValueError`. A Decimal parameter
        is accepted as a str or a `Decimal` and normalized to a `Decimal`.
        """
        ...

    def size(
        self,
        intents: Mapping[IntentKey, OpenIntent | UpdateIntent],
        data_view: DataView,
        portfolio_view: PortfolioView,
    ) -> Mapping[IntentKey, Target | RejectedUnsizable]:
        """Size all records of one decision at once, in emission order.

        Returns exactly one entry per `open` and `update`: its target or a
        rejection with a reason. Taking the whole decision lets a model size across
        intents (ADR 0003, open points) without a signature change.
        """
        ...
