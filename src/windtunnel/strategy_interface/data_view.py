"""The data view (ADR 0005, Data view)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

import numpy as np
import numpy.typing as npt

from windtunnel.kernel import BarField, Instrument, Session


class DataView(Protocol):
    """Snapshot data with a fixed cutoff at decision time, over read-only arrays.

    #58 adds `dividends()`, `splits()` and `instrument_attributes()`.
    """

    @property
    def sessions(self) -> tuple[Session, ...]:
        """Sessions from history start up to and including the cutoff."""
        ...

    @property
    def instruments(self) -> tuple[Instrument, ...]: ...

    def bars(
        self,
        field: BarField,
        instruments: Sequence[Instrument] | None = None,
        lookback: int | None = None,
    ) -> npt.NDArray[np.float64]:
        """Sessions by instruments, aligned to the calendar; a missing bar is NaN."""
        ...
