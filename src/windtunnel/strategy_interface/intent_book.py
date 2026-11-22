"""Intent book (ADR 0005, Intent book; glossary: Intent book, Intent PnL)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal

from windtunnel.kernel import Instrument, Session
from windtunnel.strategy_interface.status import IntentStatus


@dataclass(frozen=True, slots=True)
class IntentBookLeg:
    """One leg of an intent in the intent book; amounts are `Decimal`.

    `weight` is the leg's weight in force, None for a dropped leg and after a `close`
    (D8 on #60). `average_entry_price` is at scale 6 and None at zero filled quantity;
    `realized_pnl` and `commission` are at scale 2 and stay with a dropped leg.
    """

    instrument: Instrument
    weight: float | None
    filled_quantity: int
    average_entry_price: Decimal | None
    realized_pnl: Decimal
    commission: Decimal


@dataclass(frozen=True, slots=True)
class IntentPnl:
    """Realized + unrealized - commission over the legs, at scale 2 (glossary: Intent PnL).

    `stale` is true if a leg with nonzero filled quantity has a stale mark.
    """

    amount: Decimal
    stale: bool


@dataclass(frozen=True, slots=True)
class IntentBookEntry:
    """One intent in the intent book.

    `strength` and the legs' weights are those of the intent's last record that was
    neither vetoed nor rejected as unsizable (a scaled record's own, not its end state);
    None after a `close` and when no record is in force (D3, D8 on #60). `legs` are in
    that record's order, followed by the dropped legs in instrument order.
    """

    intent_id: str
    strategy_reference: str | None
    status: IntentStatus
    open_session: Session
    strength: float | None
    legs: tuple[IntentBookLeg, ...]
    intent_pnl: IntentPnl


# The intent book by intent ID: the active intents and those that became final since
# the last decision (ADR 0005, Intent book). The strategy never sees its strategy ID.
type IntentBook = Mapping[str, IntentBookEntry]
