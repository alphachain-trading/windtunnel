"""The replay of an intent's allocations (ADR 0005, Intent book; D9 on #61; D1 on #65).

Order management replays it for the intent book, Analysis for `per_intent_pnl`; both pass
`allocations` rows, so the two cannot diverge.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal

from windtunnel.intent_pnl.average_cost import FLAT, LegPosition, apply_allocation, exact_sum
from windtunnel.kernel import AllocationKind, AllocationRow, Instrument

LegKey = tuple[str, str, Instrument]
"""(strategy ID, intent ID, instrument)."""


@dataclass(frozen=True, slots=True)
class ReplayedLeg:
    """One leg replayed from its filled allocations: its position and its commission."""

    position: LegPosition
    commission: Decimal


def replay(rows: Iterable[AllocationRow]) -> Mapping[LegKey, ReplayedLeg]:
    """Each leg with at least one filled allocation in `rows`, replayed.

    The filled allocations, crossed or market, are replayed in decision order, a crossed
    allocation before the market allocation of the same decision (D9 on #61). Per leg and
    decision there is at most one of each, so the order is fixed by data, not by the
    order of `rows`. The commission is the sum of the commission shares.
    """
    filled = [r for r in rows if r.price is not None]
    legs: dict[LegKey, ReplayedLeg] = {}
    for row in sorted(filled, key=lambda r: (r.session, r.kind is AllocationKind.MARKET)):
        assert row.price is not None  # filtered above
        key = (row.strategy_id, row.intent_id, row.instrument)
        leg = legs.get(key, ReplayedLeg(FLAT, exact_sum()))
        legs[key] = ReplayedLeg(
            apply_allocation(leg.position, row.quantity, row.price),
            exact_sum(leg.commission, row.commission_share),
        )
    return legs
