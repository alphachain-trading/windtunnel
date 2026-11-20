"""Mark price (ADR 0001, Mark price and borrow; glossary: Mark-to-market)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class MarkPrice:
    """The price an instrument is marked at in one mark-to-market, at scale 6.

    `price` is the session's close; if that is missing, the last available close and
    `stale` is true.
    """

    price: Decimal
    stale: bool

    def __post_init__(self) -> None:
        if not isinstance(self.price, Decimal) or not self.price.is_finite():
            raise ValueError(f"a mark price must be a finite Decimal, got {self.price!r}")
