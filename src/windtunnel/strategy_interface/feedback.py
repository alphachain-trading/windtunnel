"""Feedback (ADR 0005, Feedback; glossary: Feedback)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from windtunnel.kernel import AllocationKind, ExpiryReason, Instrument, Lifecycle
from windtunnel.strategy_interface.fate import Fate


@dataclass(frozen=True, slots=True)
class Filled:
    """An allocation that filled: signed quantity, price at scale 6 and commission share
    at scale 2 (glossary: Commission share)."""

    instrument: Instrument
    kind: AllocationKind
    quantity: int
    price: Decimal
    commission_share: Decimal


@dataclass(frozen=True, slots=True)
class Expired:
    """An allocation that expired at its fill slot, with the reason (ADR 0001, Orders)."""

    instrument: Instrument
    kind: AllocationKind
    quantity: int
    reason: ExpiryReason


# The outcome of one allocation.
type AllocationFeedback = Filled | Expired


@dataclass(frozen=True, slots=True)
class RecordFeedback:
    """The fate of one record of the previous decision and the outcomes of its
    allocations by instrument, crossed before market (D7 on #61); a record without
    allocations has none."""

    intent_id: str
    lifecycle: Lifecycle
    fate: Fate
    allocations: tuple[AllocationFeedback, ...]


# One entry per record of the previous decision, in emission order; empty at the first
# decision. An expiry "after end of period" never reaches a feedback (D15 on #60).
type Feedback = tuple[RecordFeedback, ...]
