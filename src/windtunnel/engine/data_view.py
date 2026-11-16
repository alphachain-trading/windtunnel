"""Data view construction, shared by every backend (ADR 0005, Data view; ADR 0008)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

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
    raise NotImplementedError("#53: implemented in the Engine commit")


def data_view(market_data: MarketData, cutoff: Session) -> DataView:
    """A new immutable data view of `market_data` cut off at the end of `cutoff`."""
    raise NotImplementedError("#53: implemented in the Engine commit")
