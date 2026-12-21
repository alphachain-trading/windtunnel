"""Point-in-time units from the snapshot's splits (ADR 0001, Point-in-time units; glossary:
Cumulative split factor)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from decimal import Decimal
from fractions import Fraction

from windtunnel.kernel.instrument import Instrument
from windtunnel.kernel.session import Session


class SplitFactors:
    """The cumulative split factor F of each instrument at each session.

    F is the product of the ratios of the instrument's splits with ex-session after the
    session; a ratio is new shares per old share (4-for-1: 4, 1-for-8 reverse: 0.125) and
    enters in its stored decimal form, `Fraction(repr(ratio))`, so F is exact. F = 1 after
    the instrument's last split and for an instrument without splits.
    """

    def __init__(self, splits: Iterable[tuple[Instrument, Session, float]]) -> None:
        ratios: defaultdict[Instrument, list[tuple[Session, Fraction]]] = defaultdict(list)
        for instrument, ex_session, ratio in splits:
            ratios[instrument].append((ex_session, Fraction(repr(ratio))))
        self._ratios = {instrument: tuple(events) for instrument, events in ratios.items()}

    def _factor(self, instrument: Instrument, session: Session) -> Fraction:
        """F of `instrument` at `session`."""
        factor = Fraction(1)
        for ex_session, ratio in self._ratios.get(instrument, ()):
            if ex_session > session:
                factor *= ratio
        return factor

    def point_in_time(
        self, instrument: Instrument, session: Session, quantity: int, price: Decimal
    ) -> tuple[Fraction, Fraction]:
        """The split-adjusted `quantity` and `price` of `instrument` at `session` in actual
        shares and actual price: quantity / F and price * F, exact."""
        factor = self._factor(instrument, session)
        return Fraction(quantity) / factor, Fraction(price) * factor
