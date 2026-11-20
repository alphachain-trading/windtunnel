"""Commission interface (ADR 0004, Costs; glossary: Commission)."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Protocol

from windtunnel.kernel import CostKind, Fill


class Commission(Protocol):
    """The charges on one fill of a net order, one commission line per kind.

    Run constructs it as `Class(params)` from the run config's `commission`.
    """

    def commission_lines(self, fill: Fill) -> Mapping[CostKind, Decimal]:
        """Each commission line of `fill` as a cost at scale 2, rounded and >= 0.

        Called by Portfolio accounting when it books the fill. The fill price is the
        price after slippage. `CostKind.BORROW` is not a commission line; a line of
        amount 0 is not booked.
        """
        ...
