"""Instruments, sessions and the fill convention (GLOSSARY: Instrument, Session, Fill
convention, Fill slot, Price basis)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal, NewType

Instrument = NewType("Instrument", str)
"""One tradable security, by its snapshot identifier."""

Session = NewType("Session", date)
"""One trading day of the run's calendar, labelled by its local trading date."""

type PriceField = Literal["open", "close"]
type BarField = Literal["open", "high", "low", "close", "volume"]
type PriceBasis = Literal["split_adjusted", "raw"]


@dataclass(frozen=True, slots=True)
class FillConvention:
    """Where an order from decision time t fills: (bar offset, price field) (ADR 0001)."""

    bar_offset: int
    price_field: PriceField

    def __post_init__(self) -> None:
        if (self.bar_offset, self.price_field) not in _SUPPORTED:
            raise ValueError(
                f"unsupported fill convention ({self.bar_offset}, {self.price_field!r}); "
                "supported: (0, 'close'), (1, 'open'), (1, 'close')"
            )


_SUPPORTED: frozenset[tuple[int, str]] = frozenset({(0, "close"), (1, "open"), (1, "close")})


@dataclass(frozen=True, slots=True)
class FillSlot:
    """The one session and price field at which an order can fill."""

    session: Session
    price_field: PriceField
