"""Borrow interface (ADR 0001, Mark price and borrow; ADR 0004, Costs; glossary: Borrow)."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Protocol

from windtunnel.kernel import ParamValue


class Borrow(Protocol):
    """The charge for holding a net short position over calendar days.

    Run constructs it as `Class(normalized params)` from the run config's `borrow`.
    """

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        """The normalized form of `params` (ADR 0004, Canonical form; decision 2 on #62).

        Pure and idempotent, needs no instance: Run calls it on the class before the run
        config ID is computed and constructs the component from its result. No defaults;
        unknown or missing keys and invalid values raise `ValueError`. A Decimal parameter
        is accepted as a str or a `Decimal` and normalized to a `Decimal`.
        """
        ...

    def borrow(self, short_value: Decimal, calendar_days: int) -> Decimal:
        """The borrow on `short_value` for `calendar_days`, at scale 2, rounded and >= 0.

        Called by Portfolio accounting at the mark-to-market of session t+1 with
        `short_value` = |net short position at the end of session t| * mark price of t
        (exact) and the calendar days from t to t+1. An amount of 0 is not booked.
        """
        ...
