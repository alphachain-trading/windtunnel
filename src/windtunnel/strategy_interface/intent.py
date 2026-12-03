"""Intents (ADR 0005, Intents): one record type per lifecycle (decision 1 on #59)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Final

from windtunnel.kernel import Instrument, Lifecycle

# The composite key (strategy ID, intent ID) that identifies an intent for its whole
# life (ADR 0005, Identity).
type IntentKey = tuple[str, str]


@dataclass(frozen=True, slots=True)
class Leg:
    """One instrument of an intent with its signed relative weight (glossary: Leg)."""

    instrument: Instrument
    weight: float


@dataclass(frozen=True, slots=True)
class OpenIntent:
    """Starts an intent (glossary: Intent): its legs, strength and strategy reference.

    The framework adds the strategy ID from the run config entry; (strategy ID,
    `intent_id`) identifies the intent for its whole life. `strategy_reference` is
    carried only here, so it cannot change; it is recorded and never interpreted.
    """

    lifecycle: ClassVar[Lifecycle] = Lifecycle.OPEN

    intent_id: str
    legs: tuple[Leg, ...]
    strength: float
    strategy_reference: str | None


@dataclass(frozen=True, slots=True)
class UpdateIntent:
    """Restates an active intent's full target: legs and strength.

    Legs may be added or dropped; a dropped leg has target 0 (ADR 0005, Intents).
    """

    lifecycle: ClassVar[Lifecycle] = Lifecycle.UPDATE

    intent_id: str
    legs: tuple[Leg, ...]
    strength: float


@dataclass(frozen=True, slots=True)
class CloseIntent:
    """Ends an active intent; legs and quantities come from its filled quantities.

    `exit_reason` says why the strategy closes the intent (glossary: Exit reason): a
    non-empty string, recorded on the `close` row of the audit trail and never
    interpreted. Every `close`, including one sent again, states its own.
    """

    lifecycle: ClassVar[Lifecycle] = Lifecycle.CLOSE

    intent_id: str
    exit_reason: str


# What `decide` returns: a record of one of the three types, one per lifecycle.
type Intent = OpenIntent | UpdateIntent | CloseIntent

# The record types, for `isinstance` checks (a `type` alias cannot be used there).
INTENT_TYPES: Final = (OpenIntent, UpdateIntent, CloseIntent)
