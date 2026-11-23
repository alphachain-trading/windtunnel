"""The dividends booked at a mark-to-market, shared by every backend (ADR 0001, Dividends;
ADR 0008; D2, D10 on #58)."""

from __future__ import annotations

from decimal import Decimal

from windtunnel.kernel import Instrument, price_from_float
from windtunnel.strategy_interface import DataView


def ex_session_dividends(data_view: DataView) -> dict[Instrument, Decimal]:
    """Cash per share at scale 6 of each dividend whose ex-session is the view's last
    session.

    Taken from the view's dividends: an event is available at its ex-session's open
    (ADR 0002), so every dividend of the cutoff session is visible at its close.
    """
    session = data_view.sessions[-1]
    return {
        event.instrument: price_from_float(event.cash_per_share)
        for event in data_view.dividends()
        if event.ex_session == session
    }
