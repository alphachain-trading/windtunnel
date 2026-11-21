"""Commission interface (ADR 0004, Costs; glossary: Commission)."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Protocol

from windtunnel.kernel import CostKind, Fill, ParamValue


class Commission(Protocol):
    """The charges on one fill of a net order, one commission line per kind.

    Run constructs it as `Class(normalized params)` from the run config's `commission`.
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

    def commission_lines(self, fill: Fill) -> Mapping[CostKind, Decimal]:
        """Each commission line of `fill` as a cost at scale 2, rounded and >= 0.

        Called by Portfolio accounting when it books the fill. The fill price is the
        price after slippage. `CostKind.BORROW` is not a commission line; a line of
        amount 0 is not booked.
        """
        ...
