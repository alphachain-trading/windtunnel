"""Borrow interface (ADR 0001, Mark price and borrow; ADR 0004, Costs; glossary: Borrow)."""

from __future__ import annotations

from decimal import Decimal
from typing import Protocol


class Borrow(Protocol):
    """The charge for holding a net short position over calendar days.

    Run constructs it as `Class(params)` from the run config's `borrow`.
    """

    def borrow(self, short_value: Decimal, calendar_days: int) -> Decimal:
        """The borrow on `short_value` for `calendar_days`, at scale 2, rounded and >= 0.

        Called by Portfolio accounting at the mark-to-market of session t+1 with
        `short_value` = |net short position at the end of session t| * mark price of t
        (exact) and the calendar days from t to t+1. An amount of 0 is not booked.
        """
        ...
