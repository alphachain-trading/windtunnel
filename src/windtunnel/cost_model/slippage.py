"""Slippage interface (ADR 0003; ADR 0004, Costs; glossary: Slippage)."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Protocol

from windtunnel.kernel import ParamValue


class Slippage(Protocol):
    """The adverse difference between the reference price and the fill price.

    Run constructs it as `Class(normalized params)` from the run config's `slippage`.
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

    def fill_price(self, quantity: int, reference_price: Decimal) -> Decimal:
        """The fill price of an order of signed `quantity` at `reference_price`.

        Called by the backend. Scale 6 and never better than the reference price: at or
        above it for a buy, at or below it for a sell; the backend fails the run otherwise.
        """
        ...
