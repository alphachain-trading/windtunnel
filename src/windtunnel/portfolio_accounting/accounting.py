"""Portfolio accounting: `Decimal` cash, positions and marks (ADR 0003, ADR 0006)."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal

from windtunnel.kernel import (
    Fill,
    Instrument,
    LedgerCashRow,
    LedgerPositionRow,
    PortfolioView,
    Session,
)


class PortfolioAccounting:
    """Single source of truth for positions, cash and marks of one run.

    Every amount is quantized to its column scale before it is booked.
    """

    def __init__(self, initial_cash: Decimal) -> None:
        raise NotImplementedError

    def book_fill(self, fill: Fill) -> None:
        """Step 1 of ADR 0001."""
        raise NotImplementedError

    def mark_to_market(self, session: Session, closes: Mapping[Instrument, Decimal]) -> None:
        """Step 2 of ADR 0001; appends the session's ledger rows.

        Stage 1 (#53): a held instrument without a close fails the run (#55 adds the
        stale mark).
        """
        raise NotImplementedError

    def view(self) -> PortfolioView:
        """The state after the last mark-to-market."""
        raise NotImplementedError

    def ledger_cash(self) -> tuple[LedgerCashRow, ...]:
        raise NotImplementedError

    def ledger_positions(self) -> tuple[LedgerPositionRow, ...]:
        raise NotImplementedError
