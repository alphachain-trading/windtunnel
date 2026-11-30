"""The snapshot requests of the golden runs, by name (ADR 0007, Golden run; D4, D9 on #67).

`scripts/regenerate_golden.py` builds each committed snapshot from its request. All
tickers and values are invented.

`stage1` runs the scripted strategy on three instruments and 20 sessions, some prices
beyond scale 6. Its schedule holds a short position on BBB over a weekend with a dividend
on the short leg, produces one internal cross from opposite intents, and meets one missing
bar (CCC on 2026-03-17) that causes an expiry and a stale mark; a second dividend falls on
AAA while it is long.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, time
from typing import Final

from windtunnel.kernel import Instrument, Session
from windtunnel.snapshot import (
    Bar,
    CalendarParameters,
    Dividend,
    ExplicitParameters,
    SnapshotRequest,
    SyntheticParameters,
)

# --- stage1 ---------------------------------------------------------------------------

_DAYS: Final = (2, 3, 4, 5, 6, 9, 10, 11, 12, 13, 16, 17, 18, 19, 20, 23, 24, 25, 26, 27)
_SESSIONS: Final = tuple(Session(date(2026, 3, day)) for day in _DAYS)

# Open and close per session; None is a missing bar.
_PRICES: Final[dict[str, tuple[tuple[float, float] | None, ...]]] = {
    "AAA": (
        (50.0, 50.1),
        (50.2, 50.15),
        (50.1234565, 50.6),
        (50.75, 50.8),
        (50.9, 51.2),
        (51.3, 51.15),
        (51.05, 50.7),
        (50.6, 50.75),
        (50.85, 51.0),
        (51.1, 51.35),
        (51.45, 51.25),
        (51.2, 51.5),
        (51.65, 51.85),
        (51.9, 51.8),
        (51.7, 51.95),
        (52.05, 52.2),
        (52.3, 52.25),
        (52.15, 52.3),
        (52.4, 52.55),
        (52.65, 52.7),
    ),
    "BBB": (
        (30.0, 30.1),
        (30.15, 30.0),
        (30.05, 29.95),
        (29.9, 29.8),
        (29.75, 29.6),
        (29.4, 29.45),
        (29.55, 29.6123455),
        (29.7, 29.65),
        (29.6, 29.4),
        (29.35, 29.45),
        (29.5, 29.6),
        (29.65, 29.75),
        (29.8, 29.9),
        (29.95, 29.75),
        (29.7, 29.6),
        (29.55, 29.45),
        (29.4, 29.3),
        (29.25, 29.4),
        (29.45, 29.55),
        (29.6, 29.5),
    ),
    "CCC": (
        (80.0, 80.2),
        (80.3, 80.15),
        (80.1, 79.9),
        (79.8, 80.35),
        (80.45, 80.8),
        (80.9, 81.1),
        (81.2, 81.25),
        (81.15, 81.5),
        (81.6, 81.4),
        (81.3, 81.0),
        (80.95, 81.1),
        None,
        (80.7, 80.95),
        (81.05, 81.3),
        (81.4, 81.65),
        (81.75, 81.55),
        (81.5, 81.35),
        (81.2, 81.55),
        (81.65, 81.8),
        (81.9, 82.0),
    ),
}


def _bars() -> tuple[Bar, ...]:
    return tuple(
        Bar(
            instrument=Instrument(instrument),
            session=session,
            open=prices[0],
            high=max(prices),
            low=min(prices),
            close=prices[1],
            volume=1000.0,
        )
        for instrument, rows in _PRICES.items()
        for session, prices in zip(_SESSIONS, rows, strict=True)
        if prices is not None
    )


_STAGE1: Final = SnapshotRequest(
    instruments=tuple(Instrument(instrument) for instrument in _PRICES),
    period_start=_SESSIONS[0],
    period_end=_SESSIONS[-1],
    exchange="SYNTH",
    source_parameters=SyntheticParameters(
        generator="explicit",
        seed=0,
        generator_parameters=ExplicitParameters(
            calendar=CalendarParameters(
                sessions=_SESSIONS,
                open_time=time(9, 30),
                close_time=time(16, 0),
                timezone="America/New_York",
            ),
            bars=_bars(),
            dividends=(
                Dividend(Instrument("BBB"), Session(date(2026, 3, 9)), 0.2345675),
                Dividend(Instrument("AAA"), Session(date(2026, 3, 19)), 0.15),
            ),
            splits=(),
            instrument_attributes={
                Instrument(instrument): {"currency": "USD"} for instrument in _PRICES
            },
        ),
    ),
)


SNAPSHOT_REQUESTS: Final[Mapping[str, SnapshotRequest]] = {"stage1": _STAGE1}
