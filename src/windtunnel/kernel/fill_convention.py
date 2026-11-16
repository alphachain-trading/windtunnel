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
    """The pair (bar offset, price field) of the run config (glossary: Fill convention)."""

    bar_offset: int
    price_field: PriceField


@dataclass(frozen=True, slots=True)
class FillSlot:
    """The one session and price field at which an order can fill (glossary: Fill slot)."""

    session: Session
    price_field: PriceField
