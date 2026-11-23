"""Portfolio accounting interface (ADR 0001, Step order; ADR 0008, Wiring)."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Protocol

from windtunnel.kernel import (
    CostKind,
    CostLineRow,
    DividendLineRow,
    Fill,
    Instrument,
    LedgerCashRow,
    LedgerPositionRow,
    MarkPrice,
    PortfolioView,
    Session,
)


class PortfolioAccounting(Protocol):
    """Positions per instrument and `Decimal` cash, booked from fills and marks.

    Every amount is quantized to its column scale before booking (ADR 0006).
    """

    def book_fill(self, fill: Fill) -> Mapping[CostKind, Decimal]:
        """Step 1 or the final step: book a fill into positions and cash, and its
        commission lines into cash and the cost lines.

        Returns the commission lines it booked, per kind in booking order, each checked
        and at scale 2; a line of amount 0 is not booked and not returned. The Engine
        passes them on to Order management, which splits each line onto the order's
        market allocations (D2 on #61); commission is computed only here.

        A fill of session t is accepted after the mark of t while the ledger rows of t
        are open: a (0, close) fill is booked in step 1 of t+1 (ADR 0001, Step order).
        """
        ...

    def mark_to_market(
        self,
        session: Session,
        marks: Mapping[Instrument, MarkPrice],
        dividends: Mapping[Instrument, Decimal],
    ) -> None:
        """Step 2: mark positions at close `session`; opens the ledger rows of `session`.

        Books borrow in arrears on the net short positions of the last closed ledger
        rows, valued at their mark price, for the calendar days since that session; and
        each cash dividend on the position of the last closed ledger rows, credited to a
        long and debited to a short, also without a mark in `session` (D1 on #58).

        `marks` holds the mark price of every instrument with an available close;
        `dividends` the cash per share at scale 6 of every dividend whose ex-session is
        `session` (D2 on #58).
        """
        ...

    def close_ledger(self, session: Session) -> None:
        """Append the ledger rows of the marked `session`, once every fill with a fill
        session at or before it is booked; a held position without a mark fails."""
        ...

    def portfolio_view(self) -> PortfolioView:
        """Step 3: the immutable state after the last mark-to-market and every fill so far."""
        ...

    def ledger_cash_table(self) -> tuple[LedgerCashRow, ...]:
        """The `ledger_cash` result table."""
        ...

    def ledger_positions_table(self) -> tuple[LedgerPositionRow, ...]:
        """The `ledger_positions` result table."""
        ...

    def cost_lines_table(self) -> tuple[CostLineRow, ...]:
        """The `cost_lines` result table: commission lines per fill and borrow."""
        ...

    def dividend_lines_table(self) -> tuple[DividendLineRow, ...]:
        """The `dividend_lines` result table: one row per booked cash dividend."""
        ...
