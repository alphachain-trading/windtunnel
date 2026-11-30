"""The total-return index of the strategy library (glossary: Total return; D3 on #19;
#192), plain library code a strategy calls (ADR 0005); not a component path.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
from numpy.typing import NDArray

from windtunnel.kernel import Instrument
from windtunnel.strategy_interface import BarField, DataView


def total_return_index(view: DataView, instruments: Sequence[Instrument]) -> NDArray[np.float64]:
    """The total-return index of `instruments` (columns) over all sessions of the data
    view (rows), NaN where a session is invalid, i.e. the instrument has no close > 0.

    At the first valid session the index equals the close. For consecutive valid sessions
    p < t, index_t / index_p = (close_t + D) / close_p, where D is the cash per share of
    the instrument's dividends with ex-session in (p, t]: a dividend whose ex-session is
    invalid is credited at the next valid session, and one with ex-session at or before
    the first valid session is not credited.

    The index is computed as the close times a factor that changes only at sessions that
    credit a dividend (D1 on #192), so it equals the close exactly before the first
    credited dividend. It runs forward from the first valid session, so a session has the
    same value in every data view that contains it.
    """
    closes = view.bars(BarField.CLOSE, instruments)
    rows = {session: row for row, session in enumerate(view.sessions)}
    dividends = view.dividends()
    index = np.full(closes.shape, np.nan)
    for column, instrument in enumerate(instruments):
        valid = np.flatnonzero(closes[:, column] > 0)
        close = closes[valid, column]
        cash = np.zeros(len(valid))
        for event in dividends:
            if event.instrument != instrument:
                continue
            # The first valid session at or after the ex-session.
            k = int(np.searchsorted(valid, rows[event.ex_session]))
            if 0 < k < len(valid):
                cash[k] += event.cash_per_share
        # Without a dividend the ratio is exactly 1.0, so the factor does not drift.
        index[valid, column] = close * np.cumprod((close + cash) / close)
    return index
