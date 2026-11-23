"""The in-memory Portfolio accounting of one run (ADR 0001, ADR 0003, Money; ADR 0006).

Stage 1 subset: fills, marks, commission lines and borrow; dividends are #58.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import ROUND_HALF_EVEN, Decimal

from windtunnel.cost_model import Borrow, Commission
from windtunnel.kernel import (
    CASH_QUANTUM,
    PRICE_QUANTUM,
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


class PortfolioAccountingError(RuntimeError):
    """A booking breaks Portfolio accounting's invariants; the run fails."""


def _check_scale(value: Decimal, quantum: Decimal, name: str) -> None:
    if not value.is_finite() or value != value.quantize(quantum):
        raise PortfolioAccountingError(f"{name} {value} is not a multiple of {quantum}")


# The commission line kinds in booking order; borrow is booked at the mark-to-market.
_COMMISSION_KINDS = (CostKind.BROKERAGE, CostKind.SEC_FEE, CostKind.FINRA_TAF, CostKind.CAT_FEE)


class InMemoryPortfolioAccounting:
    """Implements `PortfolioAccounting`: `Decimal` cash and integer positions.

    Commission lines are booked with their fill; borrow at the mark-to-market of t+1 on
    the net short positions of the closed ledger rows of t, valued at their mark price,
    for the calendar days from t to t+1 (ADR 0001, Mark price and borrow; decisions 1
    and 2 on #57). A cost line of amount 0 is not booked (decision 4 on #57).
    """

    def __init__(self, initial_capital: Decimal, commission: Commission, borrow: Borrow) -> None:
        _check_scale(initial_capital, CASH_QUANTUM, "initial capital")
        self._commission = commission
        self._borrow = borrow
        self._cash = initial_capital
        self._positions: dict[Instrument, int] = {}
        # The marked session whose ledger rows are open, its marks, the last closed one.
        self._open: Session | None = None
        self._marks: dict[Instrument, MarkPrice] = {}
        self._closed: Session | None = None
        # The borrow basis: net short positions and mark prices of the closed ledger rows.
        self._shorts: list[LedgerPositionRow] = []
        self._ledger_cash: list[LedgerCashRow] = []
        self._ledger_positions: list[LedgerPositionRow] = []
        self._cost_lines: list[CostLineRow] = []
        self._dividend_lines: list[DividendLineRow] = []

    def book_fill(self, fill: Fill) -> Mapping[CostKind, Decimal]:
        _check_scale(fill.fill_price, PRICE_QUANTUM, "fill price")
        if self._closed is not None and fill.session <= self._closed:
            raise PortfolioAccountingError(
                f"fill {fill.fill_id} in session {fill.session} after the ledger rows of "
                f"{self._closed} are closed"
            )
        if self._open is not None and fill.session > self._open:
            raise PortfolioAccountingError(
                f"fill {fill.fill_id} in session {fill.session} while the ledger rows of "
                f"{self._open} are open"
            )
        # The trade value is a cash amount: quantized to scale 2 before booking (ADR 0006).
        value = (fill.fill_price * fill.quantity).quantize(CASH_QUANTUM, rounding=ROUND_HALF_EVEN)
        self._cash -= value
        quantity = self._positions.get(fill.instrument, 0) + fill.quantity
        if quantity == 0:
            self._positions.pop(fill.instrument, None)
        else:
            self._positions[fill.instrument] = quantity
        lines = self._commission.commission_lines(fill)
        unknown = sorted(set(lines) - set(_COMMISSION_KINDS))
        if unknown:
            raise PortfolioAccountingError(
                f"fill {fill.fill_id}: {unknown} are no commission lines"
            )
        booked: dict[CostKind, Decimal] = {}
        for kind in _COMMISSION_KINDS:
            if kind in lines and self._book_cost(
                fill.session, fill.instrument, kind, fill.fill_id, lines[kind]
            ):
                booked[kind] = lines[kind]
        return booked

    def mark_to_market(self, session: Session, marks: Mapping[Instrument, MarkPrice]) -> None:
        if self._open is not None:
            raise PortfolioAccountingError(
                f"mark of {session} while the ledger rows of {self._open} are open"
            )
        if self._closed is not None and session <= self._closed:
            raise PortfolioAccountingError(f"mark of {session} after the mark of {self._closed}")
        for instrument, mark in marks.items():
            _check_scale(mark.price, PRICE_QUANTUM, f"mark of {instrument}")
        self._open = session
        self._marks = dict(marks)
        if self._closed is not None:
            days = (session - self._closed).days
            for short in self._shorts:
                amount = self._borrow.borrow(-short.quantity * short.mark_price, days)
                self._book_cost(session, short.instrument, CostKind.BORROW, None, amount)

    def close_ledger(self, session: Session) -> None:
        if session != self._open:
            raise PortfolioAccountingError(
                f"closing the ledger rows of {session}, but the open session is {self._open}"
            )
        rows = []
        for instrument in sorted(self._positions):
            mark = self._marks.get(instrument)
            if mark is None:
                raise PortfolioAccountingError(
                    f"position in {instrument} at {session} has no close at or before it"
                )
            rows.append(
                LedgerPositionRow(
                    session=session,
                    instrument=instrument,
                    quantity=self._positions[instrument],
                    mark_price=mark.price,
                    mark_stale=mark.stale,
                )
            )
        self._ledger_cash.append(LedgerCashRow(session=session, cash=self._cash))
        self._ledger_positions.extend(rows)
        # Borrow accrues only up to the next mark-to-market of the period; after the last
        # one (`period_end`) nothing reads this basis (decision 1 on #57).
        self._shorts = [row for row in rows if row.quantity < 0]
        self._closed, self._open, self._marks = session, None, {}

    def _book_cost(
        self,
        session: Session,
        instrument: Instrument,
        kind: CostKind,
        fill_id: int | None,
        amount: Decimal,
    ) -> bool:
        """Book a checked cost line; False if its amount is 0 and nothing is booked."""
        if not isinstance(amount, Decimal):
            raise PortfolioAccountingError(f"{kind} of {instrument} in {session} is no Decimal")
        _check_scale(amount, CASH_QUANTUM, f"{kind} of {instrument} in {session}")
        if amount < 0:
            raise PortfolioAccountingError(f"{kind} of {instrument} in {session} is negative")
        if amount == 0:
            return False
        self._cash -= amount
        self._cost_lines.append(CostLineRow(session, instrument, kind, fill_id, amount))
        return True

    def portfolio_view(self) -> PortfolioView:
        return PortfolioView(cash=self._cash, positions=dict(self._positions))

    def ledger_cash_table(self) -> tuple[LedgerCashRow, ...]:
        return tuple(self._ledger_cash)

    def ledger_positions_table(self) -> tuple[LedgerPositionRow, ...]:
        return tuple(self._ledger_positions)

    def cost_lines_table(self) -> tuple[CostLineRow, ...]:
        return tuple(self._cost_lines)

    def dividend_lines_table(self) -> tuple[DividendLineRow, ...]:
        return tuple(self._dividend_lines)
