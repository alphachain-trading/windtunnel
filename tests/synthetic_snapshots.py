"""Build synthetic snapshots into a temporary snapshot store (test helpers).

All tickers and values are invented; the exchange is the fictitious `SYNTH`.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import time
from pathlib import Path

from windtunnel.kernel import Instrument, Session
from windtunnel.snapshot import (
    Bar,
    CalendarParameters,
    Dividend,
    ExplicitParameters,
    SnapshotRequest,
    Split,
    SyntheticParameters,
)
from windtunnel.snapshot import build_snapshot as _build

# The calendar's local open and close time and its time zone, shared with tests that need
# a session's open or close instant (D3 on #66).
OPEN_TIME = time(9, 30)
CLOSE_TIME = time(16, 0)
TIMEZONE = "America/New_York"


def build_snapshot(
    store: Path,
    sessions: tuple[Session, ...],
    bars: Iterable[Bar],
    dividends: Iterable[Dividend] = (),
    splits: Iterable[Split] = (),
    attributes: Mapping[Instrument, Mapping[str, str]] | None = None,
) -> str:
    """Build a snapshot of `bars`, `dividends` and `splits` on the calendar `sessions`;
    returns its snapshot ID. The universe is the instruments with bars; `attributes`
    defaults to currency USD for each of them."""
    bars = tuple(bars)
    instruments = tuple(sorted({b.instrument for b in bars}))
    if attributes is None:
        attributes = {i: {"currency": "USD"} for i in instruments}
    request = SnapshotRequest(
        instruments=instruments,
        period_start=sessions[0],
        period_end=sessions[-1],
        exchange="SYNTH",
        source_parameters=SyntheticParameters(
            generator="explicit",
            seed=0,
            generator_parameters=ExplicitParameters(
                calendar=CalendarParameters(
                    sessions=sessions,
                    open_time=OPEN_TIME,
                    close_time=CLOSE_TIME,
                    timezone=TIMEZONE,
                ),
                bars=bars,
                dividends=tuple(dividends),
                splits=tuple(splits),
                instrument_attributes=attributes,
            ),
        ),
    )
    store.mkdir(parents=True, exist_ok=True)
    return _build(store, request)
