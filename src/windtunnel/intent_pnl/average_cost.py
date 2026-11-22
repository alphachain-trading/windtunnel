"""Average-cost arithmetic of the intent book (ADR 0005, Intent book; D5, D9, D10 on #60;
moved here by D1 on #65).

Products run in a local context with precision 38 and `Inexact` trapped, so they are
exact or the run fails; rounding to scale 6 or 2 with ROUND_HALF_EVEN runs outside that
trap, because a rounding quantize signals `Inexact` itself. The average entry price is
computed exactly as a `Fraction` and then rounded. The global context is never used.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import (
    ROUND_HALF_EVEN,
    Context,
    Decimal,
    DivisionByZero,
    Inexact,
    InvalidOperation,
    Overflow,
)
from fractions import Fraction
from typing import Final

from windtunnel.kernel import CASH_QUANTUM

# Precision 38, the decimal columns' precision (ADR 0006, Column types).
_EXACT: Final = Context(
    prec=38,
    rounding=ROUND_HALF_EVEN,
    traps=[Inexact, InvalidOperation, Overflow, DivisionByZero],
)
_ROUNDING: Final = Context(
    prec=38, rounding=ROUND_HALF_EVEN, traps=[InvalidOperation, Overflow, DivisionByZero]
)
_PRICE_SCALE: Final = 6
ZERO_CASH: Final = Decimal("0.00")


def _cash(amount: Decimal) -> Decimal:
    return amount.quantize(CASH_QUANTUM, context=_ROUNDING)


def _price(value: Fraction) -> Decimal:
    # round() on a Fraction rounds half to even; the result is a multiple of 10**-6.
    scaled = round(value, _PRICE_SCALE) * 10**_PRICE_SCALE
    assert scaled.denominator == 1
    return Decimal(scaled.numerator).scaleb(-_PRICE_SCALE, context=_EXACT)


def exact_sum(*amounts: Decimal) -> Decimal:
    """The exact sum of `amounts`; a sum that needs more than 38 digits fails."""
    total = ZERO_CASH
    for amount in amounts:
        total = _EXACT.add(total, amount)
    return total


@dataclass(frozen=True, slots=True)
class LegPosition:
    """One intent leg replayed from its filled allocations, crossed or market: signed
    quantity, average entry price at scale 6 (None at zero quantity) and realized PnL at
    scale 2."""

    quantity: int
    average_entry_price: Decimal | None
    realized_pnl: Decimal


FLAT: Final = LegPosition(0, None, ZERO_CASH)


def apply_allocation(leg: LegPosition, quantity: int, price: Decimal) -> LegPosition:
    """The leg after a filled allocation of signed `quantity` at `price` (scale 6): the
    fill price of a market allocation or the reference price of a crossed one.

    A growing allocation changes the average entry price, which restarts at its price from
    zero quantity. A reducing allocation realizes (average entry price - price) * reducing
    quantity change, quantized to scale 2 per allocation; on a flip the reducing part
    realizes and the rest opens at the price.
    """
    held = leg.quantity
    after = held + quantity
    if held == 0:
        return LegPosition(after, price, leg.realized_pnl)
    assert leg.average_entry_price is not None  # nonzero quantity has a price
    average = leg.average_entry_price
    if (held > 0) == (quantity > 0):
        exact = (Fraction(average) * held + Fraction(price) * quantity) / after
        return LegPosition(after, _price(exact), leg.realized_pnl)
    reducing = -held if abs(quantity) > abs(held) else quantity
    pnl = _cash(_EXACT.multiply(_EXACT.subtract(average, price), reducing))
    realized = exact_sum(leg.realized_pnl, pnl)
    if after == 0:
        return LegPosition(0, None, realized)
    if reducing == quantity:
        return LegPosition(after, average, realized)
    return LegPosition(after, price, realized)


def unrealized_pnl(leg: LegPosition, mark: Decimal) -> Decimal:
    """(mark - average entry price) * filled quantity at scale 2; 0.00 at zero quantity."""
    if leg.quantity == 0:
        return ZERO_CASH
    assert leg.average_entry_price is not None
    return _cash(_EXACT.multiply(_EXACT.subtract(mark, leg.average_entry_price), leg.quantity))
