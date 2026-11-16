"""Portfolio view (glossary: Portfolio view)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal

from windtunnel.kernel.instrument import Instrument


@dataclass(frozen=True, slots=True)
class PortfolioView:
    """The immutable copy of Portfolio accounting's state at decision time.

    `positions` holds nonzero positions only, signed (positive is long).
    """

    cash: Decimal
    positions: Mapping[Instrument, int]
