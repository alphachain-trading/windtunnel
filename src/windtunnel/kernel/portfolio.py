"""The portfolio view (GLOSSARY: Portfolio view, Position)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from windtunnel.kernel.market import Instrument, Session


@dataclass(frozen=True, slots=True)
class Position:
    """A nonzero net position in one instrument at its last mark."""

    instrument: Instrument
    quantity: int
    mark_price: Decimal
    mark_stale: bool


@dataclass(frozen=True, slots=True)
class PortfolioView:
    """Portfolio accounting's state at decision time, for Portfolio construction and the
    Risk manager. Positions are sorted by instrument."""

    session: Session
    cash: Decimal
    positions: tuple[Position, ...]
