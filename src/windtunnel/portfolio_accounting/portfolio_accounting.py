"""Portfolio accounting interface (ADR 0001, Step order; ADR 0008, Wiring)."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Protocol

from windtunnel.kernel import (
    Fill,
    Instrument,
    LedgerCashRow,
    LedgerPositionRow,
    PortfolioView,
    Session,
)


class PortfolioAccounting(Protocol):
    """Positions per instrument and `Decimal` cash, booked from fills and marks.

    Every amount is quantized to its column scale before booking (ADR 0006).
    """

    def book_fill(self, fill: Fill) -> None:
        """Step 1: book a fill into positions and cash."""
        ...

    def mark_to_market(self, session: Session, marks: Mapping[Instrument, Decimal]) -> None:
        """Step 2: mark positions at close `session` and append the ledger rows.

        `marks` holds the close of each instrument at scale 6.
        """
        ...

    def portfolio_view(self) -> PortfolioView:
        """Step 3: the immutable state after the last mark-to-market."""
        ...

    def ledger_cash_table(self) -> tuple[LedgerCashRow, ...]:
        """The `ledger_cash` result table."""
        ...

    def ledger_positions_table(self) -> tuple[LedgerPositionRow, ...]:
        """The `ledger_positions` result table."""
        ...
