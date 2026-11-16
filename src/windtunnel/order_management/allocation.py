"""Allocation (glossary: Allocation). Stage 1 subset (#53): market allocations only (#61)."""

from __future__ import annotations

from dataclasses import dataclass

from windtunnel.kernel import Instrument


@dataclass(frozen=True, slots=True)
class Allocation:
    """The share of one intent in the order on one instrument from one decision."""

    strategy_id: str
    intent_id: str
    instrument: Instrument
    quantity: int
