"""Mark prices, shared by every backend (ADR 0001, Mark price and borrow; ADR 0008)."""

from __future__ import annotations

import math

from windtunnel.kernel import Instrument, MarkPrice, price_from_float
from windtunnel.strategy_interface import BarField, DataView


def mark_prices(data_view: DataView) -> dict[Instrument, MarkPrice]:
    """The mark price of each instrument at the close of the view's last session.

    The close of that session, or else the last available close since the history start
    with `stale` true; an instrument without any close in the view has no entry. No age
    limit: long-stale positions are the Risk manager's or a delisting policy's (#38, #75).
    """
    closes = data_view.bars(BarField.CLOSE)
    last = len(data_view.sessions) - 1
    marks: dict[Instrument, MarkPrice] = {}
    for column, instrument in enumerate(data_view.instruments):
        for row in range(last, -1, -1):
            close = float(closes[row, column])
            if not math.isnan(close):
                marks[instrument] = MarkPrice(price_from_float(close), stale=row != last)
                break
    return marks
