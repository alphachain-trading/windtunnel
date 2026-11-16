"""The in-memory Portfolio accounting of one run (ADR 0001, ADR 0003, Money; ADR 0006).

Stage 1 subset (#53): fills and close marks; commission, borrow and dividends are #57
and #58, the stale mark is #55.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import ROUND_HALF_EVEN, Decimal

from windtunnel.kernel import (
    CASH_QUANTUM,
    PRICE_QUANTUM,
    Fill,
    Instrument,
    LedgerCashRow,
    LedgerPositionRow,
    PortfolioView,
    Session,
)


class PortfolioAccountingError(RuntimeError):
    """A booking breaks Portfolio accounting's invariants; the run fails."""


def _check_scale(value: Decimal, quantum: Decimal, name: str) -> None:
    if not value.is_finite() or value != value.quantize(quantum):
        raise PortfolioAccountingError(f"{name} {value} is not a multiple of {quantum}")


class InMemoryPortfolioAccounting:
    """Implements `PortfolioAccounting`: `Decimal` cash and integer positions."""

    def __init__(self, initial_capital: Decimal) -> None:
        _check_scale(initial_capital, CASH_QUANTUM, "initial capital")
        self._cash = initial_capital
        self._positions: dict[Instrument, int] = {}
        self._last_mark: Session | None = None
        self._ledger_cash: list[LedgerCashRow] = []
        self._ledger_positions: list[LedgerPositionRow] = []

    def book_fill(self, fill: Fill) -> None:
        _check_scale(fill.fill_price, PRICE_QUANTUM, "fill price")
        if self._last_mark is not None and fill.session <= self._last_mark:
            raise PortfolioAccountingError(
                f"fill {fill.fill_id} in session {fill.session} after the mark of {self._last_mark}"
            )
        # The trade value is a cash amount: quantized to scale 2 before booking (ADR 0006).
        value = (fill.fill_price * fill.quantity).quantize(CASH_QUANTUM, rounding=ROUND_HALF_EVEN)
        self._cash -= value
        quantity = self._positions.get(fill.instrument, 0) + fill.quantity
        if quantity == 0:
            self._positions.pop(fill.instrument, None)
        else:
            self._positions[fill.instrument] = quantity

    def mark_to_market(self, session: Session, marks: Mapping[Instrument, Decimal]) -> None:
        if self._last_mark is not None and session <= self._last_mark:
            raise PortfolioAccountingError(f"mark of {session} after the mark of {self._last_mark}")
        rows = []
        for instrument in sorted(self._positions):
            mark = marks.get(instrument)
            if mark is None:
                raise PortfolioAccountingError(
                    f"no close for {instrument} at {session}; the stale mark is #55"
                )
            _check_scale(mark, PRICE_QUANTUM, f"mark of {instrument}")
            rows.append(
                LedgerPositionRow(
                    session=session,
                    instrument=instrument,
                    quantity=self._positions[instrument],
                    mark_price=mark,
                    mark_stale=False,
                )
            )
        self._last_mark = session
        self._ledger_cash.append(LedgerCashRow(session=session, cash=self._cash))
        self._ledger_positions.extend(rows)

    def portfolio_view(self) -> PortfolioView:
        return PortfolioView(cash=self._cash, positions=dict(self._positions))

    def ledger_cash_table(self) -> tuple[LedgerCashRow, ...]:
        return tuple(self._ledger_cash)

    def ledger_positions_table(self) -> tuple[LedgerPositionRow, ...]:
        return tuple(self._ledger_positions)
