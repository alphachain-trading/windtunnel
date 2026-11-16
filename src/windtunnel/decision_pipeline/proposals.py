"""Targets, proposed orders and fates (ADR 0003; GLOSSARY: Target, Proposed order)."""

from __future__ import annotations

from dataclasses import dataclass

from windtunnel.kernel import Instrument
from windtunnel.strategy_interface import Intent, IntentKey


@dataclass(frozen=True, slots=True)
class LegQuantity:
    instrument: Instrument
    quantity: int


@dataclass(frozen=True, slots=True)
class StrategyRecord:
    """An intent record as emitted, with the strategy ID the framework sets."""

    strategy_id: str
    intent: Intent

    @property
    def key(self) -> IntentKey:
        return IntentKey(self.strategy_id, self.intent.intent_id)


@dataclass(frozen=True, slots=True)
class Target:
    """Per-leg quantities Portfolio construction sizes for an `open` or `update`."""

    legs: tuple[LegQuantity, ...]


@dataclass(frozen=True, slots=True)
class ProposedOrder:
    """Per-leg signed quantity of one record: target minus filled (`close`: minus filled)."""

    record: StrategyRecord
    target: Target | None
    legs: tuple[LegQuantity, ...]


@dataclass(frozen=True, slots=True)
class Passed:
    pass


@dataclass(frozen=True, slots=True)
class Scaled:
    factor: float
    reason: str


@dataclass(frozen=True, slots=True)
class Vetoed:
    reason: str


@dataclass(frozen=True, slots=True)
class RejectedUnsizable:
    reason: str


type RiskDecision = Passed | Scaled | Vetoed
type Fate = Passed | Scaled | Vetoed | RejectedUnsizable
