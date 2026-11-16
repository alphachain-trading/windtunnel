"""Fill convention and fill slot (ADR 0001, Fill convention)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from windtunnel.kernel.session import Session


class PriceField(StrEnum):
    """A price field a fill convention can select (ADR 0001)."""

    OPEN = "open"
    CLOSE = "close"


@dataclass(frozen=True, slots=True)
class FillConvention:
    """The pair (bar offset, price field) of the run config (glossary: Fill convention).

    Valid: (0, close), (1, open), (1, close). (0, open) lies before the decision.
    """

    bar_offset: int
    price_field: PriceField

    def __post_init__(self) -> None:
        if isinstance(self.bar_offset, bool) or self.bar_offset not in (0, 1):
            raise ValueError(f"bar_offset must be 0 or 1, got {self.bar_offset!r}")
        try:
            price_field = PriceField(self.price_field)
        except ValueError:
            raise ValueError(f"unknown price field {self.price_field!r}") from None
        object.__setattr__(self, "price_field", price_field)
        if (self.bar_offset, price_field) == (0, PriceField.OPEN):
            raise ValueError("fill convention (0, open) lies before the decision")


@dataclass(frozen=True, slots=True)
class FillSlot:
    """The one session and price field at which an order can fill (glossary: Fill slot)."""

    session: Session
    price_field: PriceField
