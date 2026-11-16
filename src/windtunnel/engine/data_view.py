"""Data view construction, shared by every backend (ADR 0005, Data view; ADR 0008).

The snapshot's bars are pivoted once into dense read-only arrays (`MarketData`); each
data view is a new immutable object with a fixed cutoff that slices them without
copying, so a view kept from session t never shows later data.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from types import MappingProxyType
from typing import cast

import numpy as np
from numpy.typing import NDArray

from windtunnel.kernel import Instrument, Session
from windtunnel.snapshot import Snapshot
from windtunnel.strategy_interface import BarField, DataView


@dataclass(frozen=True, slots=True)
class MarketData:
    """The dense, read-only arrays every data view of a run slices without copying.

    `sessions` are the calendar sessions from history start to the period end,
    `instruments` the universe; each array is sessions-by-instruments, NaN where missing.
    """

    sessions: tuple[Session, ...]
    instruments: tuple[Instrument, ...]
    bars: Mapping[BarField, NDArray[np.float64]]


def load_market_data(
    snapshot: Snapshot,
    instruments: tuple[Instrument, ...],
    history_start: Session,
    period_end: Session,
) -> MarketData:
    """Pivot the snapshot's bars once into dense read-only arrays."""
    # The snapshot schema makes these columns non-null (ADR 0002).
    calendar = cast("list[date]", snapshot.calendar.column("session").to_pylist())
    sessions = tuple(Session(s) for s in calendar if history_start <= s <= period_end)
    row_of = {s: i for i, s in enumerate(sessions)}
    column_of = {instrument: j for j, instrument in enumerate(instruments)}
    shape = (len(sessions), len(instruments))
    arrays = {field: np.full(shape, np.nan, dtype=np.float64) for field in BarField}
    bars = snapshot.bars
    bar_instruments = cast("list[str]", bars.column("instrument").to_pylist())
    bar_sessions = cast("list[date]", bars.column("session").to_pylist())
    rows = [
        (k, row_of[Session(s)], column_of[Instrument(i)])
        for k, (i, s) in enumerate(zip(bar_instruments, bar_sessions, strict=True))
        if Session(s) in row_of and Instrument(i) in column_of
    ]
    for field, array in arrays.items():
        values: list[float | None] = bars.column(str(field)).to_pylist()
        for k, row, column in rows:
            value = values[k]
            if value is not None:
                array[row, column] = value
        array.setflags(write=False)
    return MarketData(
        sessions=sessions, instruments=instruments, bars=MappingProxyType(dict(arrays))
    )


@dataclass(frozen=True, slots=True)
class _CutoffDataView:
    """A data view of `market_data` holding the sessions before `end` (exclusive)."""

    market_data: MarketData
    end: int

    @property
    def sessions(self) -> tuple[Session, ...]:
        return self.market_data.sessions[: self.end]

    @property
    def instruments(self) -> tuple[Instrument, ...]:
        return self.market_data.instruments

    def bars(
        self,
        field: BarField,
        instruments: Sequence[Instrument] | None = None,
        lookback: int | None = None,
    ) -> NDArray[np.float64]:
        start = 0
        if lookback is not None:
            if isinstance(lookback, bool) or not isinstance(lookback, int) or lookback < 0:
                raise ValueError(f"lookback must be a non-negative int, got {lookback!r}")
            start = max(0, self.end - lookback)
        rows = self.market_data.bars[BarField(field)][start : self.end]
        if instruments is None:
            return rows
        known = self.market_data.instruments
        unknown = [i for i in instruments if i not in known]
        if unknown:
            raise KeyError(f"instruments not in the universe: {unknown}")
        selected = rows[:, [known.index(i) for i in instruments]]
        selected.setflags(write=False)
        return selected


def data_view(market_data: MarketData, cutoff: Session) -> DataView:
    """A new immutable data view of `market_data` cut off at the end of `cutoff`."""
    try:
        index = market_data.sessions.index(cutoff)
    except ValueError:
        raise ValueError(f"cutoff {cutoff} is not a session of the market data") from None
    return _CutoffDataView(market_data=market_data, end=index + 1)
