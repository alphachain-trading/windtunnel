"""Intents (ADR 0005, Intents). Stage 1 subset (#53): lifecycle `open` only (#59)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from windtunnel.kernel import Instrument

# The composite key (strategy ID, intent ID) that identifies an intent for its whole
# life (ADR 0005, Identity).
type IntentKey = tuple[str, str]


class Lifecycle(StrEnum):
    """The lifecycle of a strategy's record about an intent; #59 adds update and close."""

    OPEN = "open"


@dataclass(frozen=True, slots=True)
class Leg:
    """One instrument of an intent with its signed relative weight (glossary: Leg)."""

    instrument: Instrument
    weight: float


@dataclass(frozen=True, slots=True)
class Intent:
    """What `decide` returns: the target state of a bundle of legs (glossary: Intent).

    The framework adds the strategy ID from the run config entry; (strategy ID,
    `intent_id`) identifies the intent for its whole life. `strategy_reference` is set
    at `open`, recorded and never interpreted.
    """

    intent_id: str
    lifecycle: Lifecycle
    legs: tuple[Leg, ...]
    strength: float
    strategy_reference: str | None
