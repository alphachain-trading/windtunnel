"""The cost estimate of the decision context (ADR 0005, Shape of a strategy; glossary: Cost
estimate)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from windtunnel.strategy_interface.fate import RejectedUnsizable
from windtunnel.strategy_interface.intent import Leg


@dataclass(frozen=True, slots=True)
class RoundTripEstimate:
    """The round-trip cost of legs (commission, slippage and borrow) and their gross
    notional, both in currency."""

    cost: Decimal
    gross_notional: Decimal


class CostEstimate(Protocol):
    """The pre-trade cost estimate a strategy gets at decision time.

    Built by the decision pipeline per decision from the run's own Portfolio construction,
    commission, slippage and borrow. It sizes `legs` against an empty portfolio (no
    positions, the run's initial capital as cash) at the decision's closes, so besides its
    arguments it depends only on the data view and the run config. It returns no
    quantities, books nothing and never exposes the portfolio view.

    Scope limits: it ignores netting and internal crosses (commission is per net order),
    it applies the run's slippage instance directly, and it prices borrow with one call
    over the holding period at the decision's closes (see `round_trip_cost`).
    """

    def round_trip(
        self, legs: Sequence[Leg], holding_days: int
    ) -> RoundTripEstimate | RejectedUnsizable:
        """The round trip of `legs` held for `holding_days` calendar days, or the reason
        Portfolio construction cannot size them.

        Sizing happens only when this is called. A misbehaving Portfolio construction
        fails the run, as on the decision path.
        """
        ...
