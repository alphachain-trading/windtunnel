"""Hand-shaped price paths for synthetic snapshot requests (test helpers).

Only the shapes the tests use; tickers and values are invented.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date

from windtunnel.kernel import Instrument, Session
from windtunnel.snapshot import Bar


def constant(instrument: str, sessions: Iterable[date], price: float) -> tuple[Bar, ...]:
    """One bar per session with every price field equal to `price`."""
    return tuple(
        Bar(
            instrument=Instrument(instrument),
            session=Session(session),
            open=price,
            high=price,
            low=price,
            close=price,
            volume=1000.0,
        )
        for session in sessions
    )


def gap(bars: Iterable[Bar], missing: Iterable[date]) -> tuple[Bar, ...]:
    """The bars without those of the `missing` sessions: a gap has no row."""
    dropped = set(missing)
    return tuple(b for b in bars if b.session not in dropped)
