"""Data view (ADR 0005, Data view): sessions, instruments, bars, corporate-action events
and instrument attributes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from windtunnel.kernel import Instrument, Session


class BarField(StrEnum):
    """A field of the daily bar (ADR 0002, `bars` table)."""

    OPEN = "open"
    HIGH = "high"
    LOW = "low"
    CLOSE = "close"
    VOLUME = "volume"


@dataclass(frozen=True, slots=True)
class DividendEvent:
    """A cash dividend (glossary: Corporate action), in the snapshot's price basis.

    `available_at` is a timezone-aware UTC instant (ADR 0002, Availability time).
    """

    instrument: Instrument
    ex_session: Session
    available_at: datetime
    cash_per_share: float


@dataclass(frozen=True, slots=True)
class SplitEvent:
    """A split (glossary: Corporate action); `ratio` is new shares per old share (ADR 0002).

    `available_at` is a timezone-aware UTC instant (ADR 0002, Availability time).
    """

    instrument: Instrument
    ex_session: Session
    available_at: datetime
    ratio: float


class DataView(Protocol):
    """The snapshot data cut off at decision time (glossary: Data view).

    Immutable with a fixed cutoff; arrays are read-only (`writeable=False`).
    """

    @property
    def sessions(self) -> tuple[Session, ...]:
        """The calendar sessions from history start to the cutoff, ascending."""
        ...

    @property
    def instruments(self) -> tuple[Instrument, ...]:
        """The universe, in column order of `bars`."""
        ...

    def bars(
        self,
        field: BarField,
        instruments: Sequence[Instrument] | None = None,
        lookback: int | None = None,
    ) -> NDArray[np.float64]:
        """A dense sessions-by-instruments array; a missing bar or null field is NaN.

        `instruments` selects and orders columns (all if None); `lookback` keeps the
        last `lookback` sessions (all if None).
        """
        ...

    def dividends(self) -> tuple[DividendEvent, ...]:
        """The dividends of the universe with ex-session at or after history start and
        `available_at` at or before the cutoff session's close, by (ex-session,
        instrument) (D3, D9 on #58)."""
        ...

    def splits(self) -> tuple[SplitEvent, ...]:
        """The splits of the universe with ex-session at or after history start and
        `available_at` at or before the cutoff session's close, by (ex-session,
        instrument) (D3, D9 on #58)."""
        ...

    def instrument_attributes(self) -> Mapping[Instrument, Mapping[str, str]]:
        """Read-only: each instrument of the universe to its attributes (name to value).

        An instrument without attributes maps to an empty mapping; a null attribute is
        left out (D4, D8 on #58). Static as of `fetched_at`, so they contain look-ahead
        (ADR 0005, Consequences).
        """
        ...
