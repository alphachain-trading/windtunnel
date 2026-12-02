"""Builds yfinance responses for tests (#68, decision of 2026-11-16).

No recorded Yahoo data: Yahoo's data is for personal use only. A response here has the
structure of a real `Ticker.history(auto_adjust=False, actions=True)` response (column
names and order, dtypes, a timezone-aware `Date` index at the exchange's local
midnight, dividends and splits as columns where 0 means no event) with invented,
consistent values for the fictional ticker `WTFX` on real XNYS sessions.

The values are split-adjusted, as Yahoo delivers them: the 2-for-1 split on SPLIT_EX
does not break the price series, and the dividend is in post-split terms. `Adj Close`
is additionally dividend-adjusted before the ex-date. tests/test_yfinance_live.py
checks that a real response still has this structure.
"""

from __future__ import annotations

from datetime import date

import exchange_calendars  # type: ignore[import-untyped]  # no stubs or py.typed
import numpy as np
import pandas as pd
from numpy.typing import NDArray

TICKER = "WTFX"
EXCHANGE = "XNYS"
TIMEZONE = "America/New_York"
# Includes Thanksgiving (2024-11-28, no session) and its early close (2024-11-29).
FIRST = date(2024, 11, 18)
LAST = date(2024, 12, 6)
DIVIDEND_EX = date(2024, 11, 22)
DIVIDEND = 0.12
SPLIT_EX = date(2024, 12, 2)
SPLIT_RATIO = 2.0
COLUMNS = ("Open", "High", "Low", "Close", "Adj Close", "Volume", "Dividends", "Stock Splits")


def sessions(first: date = FIRST, last: date = LAST) -> list[date]:
    """The real XNYS sessions from `first` to `last`."""
    calendar = exchange_calendars.get_calendar(EXCHANGE)
    return [ts.date() for ts in calendar.sessions_in_range(first, last)]


def index(dates: list[date]) -> pd.DatetimeIndex:
    """A yfinance daily index: local midnight in the exchange's time zone, unit seconds."""
    naive = pd.DatetimeIndex([pd.Timestamp(d) for d in dates]).as_unit("s")
    return naive.tz_localize(TIMEZONE).rename("Date")


def response(base: float = 25.0, dates: list[date] | None = None) -> pd.DataFrame:
    """A response for the sessions `dates` (default: FIRST to LAST) at price level `base`."""
    dates = sessions() if dates is None else dates
    n = len(dates)
    return response_from_closes(
        np.round(base + 0.15 * np.arange(n) + 0.4 * np.sin(np.arange(n)), 6), dates
    )


def response_from_closes(close: NDArray[np.float64], dates: list[date]) -> pd.DataFrame:
    """A response for the sessions `dates` with the closes `close`, one per session; open,
    high, low, volume and the events follow from them as in `response`."""
    n = len(dates)
    open_ = np.round(np.concatenate(([close[0] - 0.1], close[:-1] + 0.05)), 6)
    high = np.round(np.maximum(open_, close) + 0.3, 6)
    low = np.round(np.minimum(open_, close) - 0.3, 6)
    volume = (1_000_000 + 25_000 * np.arange(n)).astype(np.int64)
    dividends = np.array([DIVIDEND if d == DIVIDEND_EX else 0.0 for d in dates])
    splits = np.array([SPLIT_RATIO if d == SPLIT_EX else 0.0 for d in dates])
    adj_close = close.copy()
    if DIVIDEND_EX in dates and dates.index(DIVIDEND_EX) > 0:
        ex = dates.index(DIVIDEND_EX)
        factor = 1.0 - DIVIDEND / close[ex - 1]
        adj_close[:ex] = np.round(close[:ex] * factor, 6)
    return pd.DataFrame(
        {
            "Open": open_,
            "High": high,
            "Low": low,
            "Close": close,
            "Adj Close": adj_close,
            "Volume": volume,
            "Dividends": dividends,
            "Stock Splits": splits,
        },
        index=index(dates),
        columns=list(COLUMNS),
    )
