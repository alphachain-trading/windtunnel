"""A Scripted strategy that asks the cost estimate at every decision (#297).

It records each answer in `ANSWERS`, which the test clears before a run. The legs are
fixed: AAA +1 and BBB -1, with a holding period of `HOLDING_DAYS`.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from tests.components.scripted_strategy import ScriptedStrategy
from windtunnel.kernel import Instrument, Session
from windtunnel.strategy_interface import (
    DecisionContext,
    Intent,
    Leg,
    RejectedUnsizable,
    RoundTripEstimate,
)

HOLDING_DAYS: Final = 10
ANSWERS: list[tuple[Session, RoundTripEstimate | RejectedUnsizable]] = []


class EstimateStrategy(ScriptedStrategy):
    """`ScriptedStrategy` with the same parameters; also calls the cost estimate."""

    def legs(self) -> list[Leg]:
        return [Leg(Instrument("AAA"), 1.0), Leg(Instrument("BBB"), -1.0)]

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        legs = self.legs()
        ANSWERS.append((ctx.session, ctx.cost_estimate.round_trip(legs, HOLDING_DAYS)))
        return super().decide(ctx)


class ZeroWeightEstimateStrategy(EstimateStrategy):
    """As `EstimateStrategy`, with BBB at weight 0: Portfolio construction gives it a zero
    target, which books no fill."""

    def legs(self) -> list[Leg]:
        return [Leg(Instrument("AAA"), 1.0), Leg(Instrument("BBB"), 0.0)]


class UnsortedEstimateStrategy(EstimateStrategy):
    """As `EstimateStrategy`, with three legs in an order that is neither ascending nor
    descending: BBB +1, AAA -1, CCC +1."""

    def legs(self) -> list[Leg]:
        return [
            Leg(Instrument("BBB"), 1.0),
            Leg(Instrument("AAA"), -1.0),
            Leg(Instrument("CCC"), 1.0),
        ]


class OutsideUniverseEstimateStrategy(EstimateStrategy):
    """As `EstimateStrategy`, with a short leg in ZZZ, which is not in the universe."""

    def legs(self) -> list[Leg]:
        return [Leg(Instrument("AAA"), 1.0), Leg(Instrument("ZZZ"), -1.0)]
