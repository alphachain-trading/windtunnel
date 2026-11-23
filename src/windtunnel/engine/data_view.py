"""Data view construction, shared by every backend (ADR 0005, Data view; ADR 0008).

The snapshot's bars are pivoted once into dense read-only arrays (`MarketData`); each
data view is a new immutable object with a fixed cutoff that slices them without
copying, so a view kept from session t never shows later data. Corporate-action events
are filtered by their availability time against the cutoff session's close instant, never
by session (ADR 0001; D3 on #58).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from types import MappingProxyType
from typing import cast

import numpy as np
import pyarrow as pa
from numpy.typing import NDArray

from windtunnel.kernel import Instrument, Session
from windtunnel.snapshot import Snapshot
from windtunnel.strategy_interface import BarField, DataView, DividendEvent, SplitEvent

# The snapshot's leading columns of `instruments`; every further column is an attribute.
_INSTRUMENTS_LEADING = ("instrument", "fetched_at")


@dataclass(frozen=True, slots=True)
class MarketData:
    """The dense, read-only arrays every data view of a run slices without copying.

    `sessions` are the calendar sessions from history start to the period end, `closes`
    their close instants (UTC), `instruments` the universe; each array is
    sessions-by-instruments, NaN where missing. `dividends` and `splits` are the events
    of the universe with ex-session at or after history start, by (ex-session,
    instrument); `instrument_attributes` is read-only (D3, D4, D8, D9 on #58).
    """

    sessions: tuple[Session, ...]
    closes: tuple[datetime, ...]
    instruments: tuple[Instrument, ...]
    bars: Mapping[BarField, NDArray[np.float64]]
    dividends: tuple[DividendEvent, ...]
    splits: tuple[SplitEvent, ...]
    instrument_attributes: Mapping[Instrument, Mapping[str, str]]


def load_market_data(
    snapshot: Snapshot,
    instruments: tuple[Instrument, ...],
    history_start: Session,
    period_end: Session,
) -> MarketData:
    """Pivot the snapshot's bars once into dense read-only arrays, and collect its
    corporate-action events and instrument attributes for the universe."""
    # The snapshot schema makes these columns non-null (ADR 0002).
    calendar = cast("list[date]", snapshot.calendar.column("session").to_pylist())
    calendar_closes = _instants(snapshot.calendar, "close")
    in_range = [
        (Session(s), close)
        for s, close in zip(calendar, calendar_closes, strict=True)
        if history_start <= s <= period_end
    ]
    sessions = tuple(s for s, _ in in_range)
    closes = tuple(close for _, close in in_range)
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
    universe = frozenset(instruments)
    dividends = _events(
        snapshot.dividends, "cash_per_share", DividendEvent, universe, history_start
    )
    splits = _events(snapshot.splits, "ratio", SplitEvent, universe, history_start)
    return MarketData(
        sessions=sessions,
        closes=closes,
        instruments=instruments,
        bars=MappingProxyType(dict(arrays)),
        dividends=dividends,
        splits=splits,
        instrument_attributes=_instrument_attributes(snapshot.instruments, instruments),
    )


def _instants(table: pa.Table, column: str) -> list[datetime]:
    # A safe cast: an instant with a sub-microsecond part fails instead of being truncated.
    values = table.column(column).cast(pa.timestamp("us", tz="UTC")).to_pylist()
    return cast("list[datetime]", values)


def _events[E: (DividendEvent, SplitEvent)](
    table: pa.Table,
    value_column: str,
    event: Callable[[Instrument, Session, datetime, float], E],
    universe: frozenset[Instrument],
    history_start: Session,
) -> tuple[E, ...]:
    """The events of a `dividends` or `splits` table for the universe with ex-session at
    or after history start, by (ex-session, instrument) (D3, D9 on #58). The snapshot
    schema makes every column non-null (ADR 0002)."""
    rows = zip(
        cast("list[str]", table.column("instrument").to_pylist()),
        cast("list[date]", table.column("ex_session").to_pylist()),
        _instants(table, "available_at"),
        cast("list[float]", table.column(value_column).to_pylist()),
        strict=True,
    )
    events = [
        event(Instrument(i), Session(s), at, value)
        for i, s, at, value in rows
        if Instrument(i) in universe and s >= history_start
    ]
    return tuple(sorted(events, key=lambda e: (e.ex_session, e.instrument)))


def _instrument_attributes(
    table: pa.Table, instruments: tuple[Instrument, ...]
) -> Mapping[Instrument, Mapping[str, str]]:
    """Each instrument of the universe to its non-null attributes (D4, D8 on #58)."""
    names = [name for name in table.column_names if name not in _INSTRUMENTS_LEADING]
    rows = {Instrument(row["instrument"]): row for row in table.to_pylist()}
    # Run's preconditions put every instrument of the universe in the instruments table.
    return MappingProxyType(
        {
            instrument: MappingProxyType(
                {
                    name: rows[instrument][name]
                    for name in names
                    if rows[instrument][name] is not None
                }
            )
            for instrument in instruments
        }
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

    def dividends(self) -> tuple[DividendEvent, ...]:
        cutoff = self.market_data.closes[self.end - 1]
        return tuple(e for e in self.market_data.dividends if e.available_at <= cutoff)

    def splits(self) -> tuple[SplitEvent, ...]:
        cutoff = self.market_data.closes[self.end - 1]
        return tuple(e for e in self.market_data.splits if e.available_at <= cutoff)

    def instrument_attributes(self) -> Mapping[Instrument, Mapping[str, str]]:
        return self.market_data.instrument_attributes


def data_view(market_data: MarketData, cutoff: Session) -> DataView:
    """A new immutable data view of `market_data` cut off at the end of `cutoff`."""
    try:
        index = market_data.sessions.index(cutoff)
    except ValueError:
        raise ValueError(f"cutoff {cutoff} is not a session of the market data") from None
    return _CutoffDataView(market_data=market_data, end=index + 1)
