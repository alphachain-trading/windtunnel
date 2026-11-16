"""Portfolio view (glossary: Portfolio view)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType

from windtunnel.kernel.instrument import Instrument


@dataclass(frozen=True, slots=True)
class PortfolioView:
    """The immutable copy of Portfolio accounting's state at decision time.

    `positions` holds nonzero positions only, signed (positive is long).
    """

    cash: Decimal
    positions: Mapping[Instrument, int]

    def __post_init__(self) -> None:
        positions = dict(self.positions)
        zero = sorted(i for i, q in positions.items() if q == 0)
        if zero:
            raise ValueError(f"a portfolio view holds nonzero positions only: {zero}")
        object.__setattr__(self, "positions", MappingProxyType(positions))
