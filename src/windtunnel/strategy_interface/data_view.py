"""Data view (ADR 0005, Data view). Stage 1 subset (#53): sessions, instruments, bars.

Events and instrument attributes are #58.
"""

from __future__ import annotations

from collections.abc import Sequence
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
