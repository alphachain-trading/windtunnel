"""Fill slot and reference price, shared by every backend (ADR 0001, ADR 0003).

Together they are the only interpretation of the fill convention.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from decimal import Decimal

from windtunnel.kernel import FillConvention, FillSlot, Instrument, Session, price_from_float
from windtunnel.strategy_interface import BarField, DataView


def fill_slot(
    decision_session: Session, fill_convention: FillConvention, sessions: Sequence[Session]
) -> FillSlot | None:
    """The fill slot of an order from `decision_session` on the calendar `sessions`.

    None if the slot lies after the last of `sessions` (the period end).
    """
    index = list(sessions).index(decision_session) + fill_convention.bar_offset
    if index >= len(sessions):
        return None
    return FillSlot(session=sessions[index], price_field=fill_convention.price_field)


def reference_price(instrument: Instrument, slot: FillSlot, data_view: DataView) -> Decimal | None:
    """The price the fill slot selects, at scale 6, or None if it is missing.

    `data_view` must be cut off at or after the slot's session.
    """
    sessions = data_view.sessions
    try:
        row = sessions.index(slot.session)
    except ValueError:
        raise ValueError(f"the data view ends before the fill slot {slot}") from None
    value = float(data_view.bars(BarField(slot.price_field), [instrument])[row, 0])
    if math.isnan(value):
        return None
    return price_from_float(value)
