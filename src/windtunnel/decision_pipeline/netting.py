"""The internal cross of one instrument in one decision (ADR 0003, Netting; D10 on #61)."""

from __future__ import annotations

from collections.abc import Sequence

from windtunnel.order_management import apportion


def cross_split(quantities: Sequence[int]) -> tuple[int, ...]:
    """The crossed part of each allocation on one instrument, signed like it.

    `quantities` are the nonzero signed allocations in processing order. The offsetting
    part of the two sides is crossed: the smaller side in full, the larger side pro rata
    by quantity in whole shares by the largest-remainder method, ties in processing order.
    The market part of an allocation is its quantity minus its crossed part.
    """
    if any(q == 0 for q in quantities):
        raise ValueError(f"cross_split needs nonzero quantities, got {list(quantities)}")
    bought = sum(q for q in quantities if q > 0)
    sold = -sum(q for q in quantities if q < 0)
    crossed = min(bought, sold)
    if crossed == 0:
        return (0,) * len(quantities)
    if bought == sold:
        return tuple(quantities)
    sign = 1 if bought > sold else -1
    larger = [i for i, q in enumerate(quantities) if q * sign > 0]
    result = list(quantities)
    shares = apportion(crossed, [abs(quantities[i]) for i in larger])
    for i, share in zip(larger, shares, strict=True):
        result[i] = sign * share
    return tuple(result)
