"""Allocation (glossary: Allocation)."""

from __future__ import annotations

from dataclasses import dataclass

from windtunnel.kernel import Instrument


@dataclass(frozen=True, slots=True)
class Allocation:
    """The share of one intent in the trading of one instrument from one decision.

    One type for crossed and market allocations: the kind follows from the routing, a
    market allocation travels with its net order, a crossed one is recorded per decision
    and instrument (D4 on #61).
    """

    strategy_id: str
    intent_id: str
    instrument: Instrument
    quantity: int
