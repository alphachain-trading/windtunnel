"""Build synthetic snapshots into a temporary snapshot store (test helpers).

All tickers and values are invented; the exchange is the fictitious `SYNTH`.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import time
from pathlib import Path

from windtunnel.kernel import Session
from windtunnel.snapshot import (
    Bar,
    CalendarParameters,
    ExplicitParameters,
    SnapshotRequest,
    SyntheticParameters,
)
from windtunnel.snapshot import build_snapshot as _build


def build_snapshot(store: Path, sessions: tuple[Session, ...], bars: Iterable[Bar]) -> str:
    """Build a snapshot of `bars` on the calendar `sessions`; returns its snapshot ID."""
    bars = tuple(bars)
    instruments = tuple(sorted({b.instrument for b in bars}))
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
                    open_time=time(9, 30),
                    close_time=time(16, 0),
                    timezone="America/New_York",
                ),
                bars=bars,
                dividends=(),
                splits=(),
                instrument_attributes={i: {"currency": "USD"} for i in instruments},
            ),
        ),
    )
    store.mkdir(parents=True, exist_ok=True)
    return _build(store, request)
