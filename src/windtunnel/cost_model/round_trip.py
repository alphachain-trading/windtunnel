"""The round-trip cost of a set of legs (ADR 0008, Cost model; glossary: Cost estimate)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from windtunnel.cost_model.borrow import Borrow
from windtunnel.cost_model.commission import Commission
from windtunnel.cost_model.slippage import Slippage


@dataclass(frozen=True)
class RoundTripLeg:
    """One leg of a round trip: a signed entry `quantity` and the two reference prices.

    The leg is entered with `quantity` at `entry_reference_price` and exited with
    `-quantity` at `exit_reference_price`; both are prices before slippage.
    """

    quantity: int
    entry_reference_price: Decimal
    exit_reference_price: Decimal


@dataclass(frozen=True)
class RoundTripCost:
    """The cost of a round trip, in currency, by component."""

    commission: Decimal
    slippage: Decimal
    borrow: Decimal

    @property
    def total(self) -> Decimal:
        return self.commission + self.slippage + self.borrow


def round_trip_cost(
    commission: Commission,
    slippage: Slippage,
    borrow: Borrow,
    legs: Sequence[RoundTripLeg],
    holding_days: int,
) -> RoundTripCost:
    """The round-trip cost of `legs` held for `holding_days` calendar days.

    Pure: it calls the three cost interfaces and books nothing. Per leg, an entry fill of
    `quantity` at its entry reference price and an exit fill of `-quantity` at its exit
    reference price, each priced by `slippage.fill_price`; a leg of quantity 0 books no fill
    and is skipped. Commission is the sum of all
    lines of the fills. Slippage is the sum of |q| * |fill price - reference price|,
    exact at scale 6 and never rounded; it is no cost line, the booked fills hold it.
    Borrow is one `borrow.borrow` call over the sum of |q| * entry reference price of the
    short legs. Quantities and prices are split-adjusted: the commission is called without
    the cumulative split factor, so the estimate depends on no later split (ADR 0001,
    Point-in-time units).

    Known limit: Portfolio accounting books borrow per mark-to-market interval at each
    interval's mark, rounded per interval (ADR 0004, Costs). The single call here equals
    it exactly only when the short mark is constant over the holding period and each
    daily amount is a whole number of cents. Commission and slippage equal the booked
    amounts for an order that is neither netted nor crossed with another strategy's
    (commission is per net order); this holds with one strategy per run. Before an
    instrument's last split the commission differs from the booked one, which Portfolio
    accounting computes in point-in-time units (ADR 0001, Consequences).
    """
    commission_total = Decimal(0)
    slippage_total = Decimal(0)
    short_value = Decimal(0)
    for leg in legs:
        # A zero quantity (a zero target on a zero-weight leg) books no fill: nothing to price.
        if leg.quantity == 0:
            continue
        for quantity, reference_price in (
            (leg.quantity, leg.entry_reference_price),
            (-leg.quantity, leg.exit_reference_price),
        ):
            fill_price = slippage.fill_price(quantity, reference_price)
            commission_total += sum(
                commission.commission_lines(Fraction(quantity), Fraction(fill_price)).values(),
                Decimal(0),
            )
            slippage_total += abs(quantity) * abs(fill_price - reference_price)
        if leg.quantity < 0:
            short_value += abs(leg.quantity) * leg.entry_reference_price
    return RoundTripCost(
        commission=commission_total,
        slippage=slippage_total,
        borrow=borrow.borrow(short_value, holding_days),
    )
