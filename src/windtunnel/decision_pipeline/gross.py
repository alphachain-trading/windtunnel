"""Gross notional and gross exposure (glossary: Gross notional, Gross exposure)."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal

from windtunnel.kernel import Instrument


def gross_notional(
    quantities: Mapping[Instrument, int], prices: Mapping[Instrument, Decimal]
) -> Decimal:
    """The sum over one intent's legs of |quantity| x price (glossary: Gross notional)."""
    return _sum_of_absolute_values(quantities, prices)


def gross_exposure(
    positions: Mapping[Instrument, int], prices: Mapping[Instrument, Decimal]
) -> Decimal:
    """The sum over instruments of |position| x price (glossary: Gross exposure)."""
    return _sum_of_absolute_values(positions, prices)


def _sum_of_absolute_values(
    quantities: Mapping[Instrument, int], prices: Mapping[Instrument, Decimal]
) -> Decimal:
    return sum((abs(q) * prices[i] for i, q in quantities.items()), start=Decimal(0))
