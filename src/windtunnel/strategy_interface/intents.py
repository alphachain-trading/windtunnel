"""Intents (ADR 0005, Intents; GLOSSARY: Intent, Leg, Strength)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, NamedTuple

from windtunnel.kernel import Instrument

type Lifecycle = Literal["open", "update", "close"]


class IntentKey(NamedTuple):
    """(strategy ID, intent ID): identifies an intent for its whole life."""

    strategy_id: str
    intent_id: str


@dataclass(frozen=True, slots=True)
class Leg:
    instrument: Instrument
    weight: float


@dataclass(frozen=True, slots=True)
class Intent:
    """One record a strategy emits. A `close` has no legs and no strength.

    Stage 1 (#53) accepts `open` only; #59 adds `update` and `close`.
    """

    lifecycle: Lifecycle
    intent_id: str
    legs: tuple[Leg, ...]
    strength: float | None
    strategy_reference: str | None
