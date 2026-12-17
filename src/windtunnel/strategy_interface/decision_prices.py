"""The decision-time close per instrument (glossary: Decision time)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from decimal import Decimal

from windtunnel.kernel import Instrument, price_from_float
from windtunnel.strategy_interface.data_view import BarField, DataView


def decision_closes(
    data_view: DataView, instruments: Sequence[Instrument] | None = None
) -> Mapping[Instrument, Decimal]:
    """The close of the data view's last session per instrument, through
    `price_from_float`; an instrument whose close is NaN there has no entry.

    `instruments` selects the instruments as in `DataView.bars` (all if None).
    """
    # A decision happens at a session's close, so the view holds at least that session.
    closes = data_view.bars(BarField.CLOSE, instruments, lookback=1)
    columns = data_view.instruments if instruments is None else instruments
    return {
        instrument: price_from_float(float(close))
        for instrument, close in zip(columns, closes[-1], strict=True)
        if not math.isnan(close)
    }
