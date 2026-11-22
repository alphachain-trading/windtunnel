"""Largest-remainder apportionment (ADR 0003, Netting and Fills of net orders; D10 on #61).

One function serves netting, which apportions a crossed quantity in whole shares, and the
commission split, which apportions each commission line in cents.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal

from windtunnel.kernel import CostKind


def apportion(units: int, weights: Sequence[int]) -> tuple[int, ...]:
    """`units` shared pro rata by `weights` in whole units, by the largest-remainder method.

    Each weight first gets its pro-rata share rounded down; the remaining units go one at a
    time to the largest fractional parts, ties in the order of `weights` (the processing
    order). Exact integer arithmetic: the shares add up to `units`, none is negative, and
    for `units <= sum(weights)` none exceeds its weight.
    """
    if not weights:
        raise ValueError("apportion needs at least one weight")
    if any(w <= 0 for w in weights):
        raise ValueError(f"apportion needs positive weights, got {list(weights)}")
    if units < 0:
        raise ValueError(f"apportion needs units >= 0, got {units}")
    total = sum(weights)
    shares = [units * w // total for w in weights]
    # The fractional part of share i is (units * w_i % total) / total; compare numerators.
    ranked = sorted(range(len(weights)), key=lambda i: (-(units * weights[i] % total), i))
    for i in ranked[: units - sum(shares)]:
        shares[i] += 1
    return tuple(shares)


def commission_shares(
    lines: Mapping[CostKind, Decimal], quantities: Sequence[int]
) -> tuple[Decimal, ...]:
    """Each allocation's commission share: per commission line, `apportion` in cents by
    |quantity|, summed over the lines (ADR 0006, Commission shares).

    The lines are at scale 2; Portfolio accounting checked them (D2 on #61).
    """
    weights = [abs(q) for q in quantities]
    cents = [0] * len(weights)
    for amount in lines.values():
        line_cents = amount.scaleb(2)
        assert line_cents == line_cents.to_integral_value()  # scale 2, checked upstream
        for i, share in enumerate(apportion(int(line_cents), weights)):
            cents[i] += share
    return tuple(Decimal(c).scaleb(-2) for c in cents)
