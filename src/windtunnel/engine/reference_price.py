"""Fill slot and reference price, shared by every backend (ADR 0001, ADR 0003)."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from windtunnel.kernel import FillConvention, FillSlot, Instrument, Session
from windtunnel.strategy_interface import DataView


def fill_slot(
    decision_session: Session, fill_convention: FillConvention, sessions: Sequence[Session]
) -> FillSlot | None:
    """The fill slot of an order from `decision_session` on the calendar `sessions`.

    None if the slot lies after the last of `sessions` (the period end).
    """
    raise NotImplementedError("#53: implemented in the Engine commit")


def reference_price(instrument: Instrument, slot: FillSlot, data_view: DataView) -> Decimal | None:
    """The price the fill slot selects, at scale 6, or None if it is missing.

    `data_view` must be cut off at or after the slot's session.
    """
    raise NotImplementedError("#53: implemented in the Engine commit")
