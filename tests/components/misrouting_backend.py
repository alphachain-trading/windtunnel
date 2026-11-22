"""Backends that misroute the commission of a fill (ADR 0007, Test components; D12 on #60).

Each is the native backend with one fault in the commission report to Order management,
so tests can drive Order management's guards through Run: `DroppedCommissionBackend`
never reports it, `DoubledCommissionBackend` reports it twice. Tests register them in
`windtunnel.run.backend_registry.BACKENDS`; they provide no path beyond that.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import cast

from windtunnel.backends.native import NativeBackend
from windtunnel.engine import DecisionPipeline
from windtunnel.kernel import CostKind, RunConfig
from windtunnel.order_management import OrderManagement
from windtunnel.portfolio_accounting import PortfolioAccounting
from windtunnel.snapshot import Snapshot


class _Misrouting:
    """Order management with `record_commission` replaced; everything else delegates."""

    def __init__(self, inner: OrderManagement, times: int) -> None:
        self._inner = inner
        self._times = times

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)

    def record_commission(self, fill_id: int, lines: Mapping[CostKind, Decimal]) -> None:
        for _ in range(self._times):
            self._inner.record_commission(fill_id, lines)


class _MisroutingBackend(NativeBackend):
    TIMES = 1

    def run(
        self,
        config: RunConfig,
        snapshot: Snapshot,
        pipeline: DecisionPipeline,
        accounting: PortfolioAccounting,
        order_management: OrderManagement,
    ) -> None:
        misrouting = cast(OrderManagement, _Misrouting(order_management, self.TIMES))
        super().run(config, snapshot, pipeline, accounting, misrouting)


class DroppedCommissionBackend(_MisroutingBackend):
    """Never passes a fill's commission on to Order management."""

    TIMES = 0


class DoubledCommissionBackend(_MisroutingBackend):
    """Passes each fill's commission on to Order management twice."""

    TIMES = 2
