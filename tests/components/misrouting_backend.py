"""Backends that misroute the commission of a fill (ADR 0007, Test components; D12 on #60).

Each is the native backend with one fault in what it reports to Order management, so
tests can drive Order management's guards through Run: `DroppedCommissionBackend` never
reports a fill's commission lines, `DoubledCommissionBackend` reports them twice;
`DroppedCrossSettlementBackend` never triggers the settlement of internal crosses,
`DoubledCrossSettlementBackend` triggers it twice (D1 on #61). The same holds for the
ledger rows reported to Portfolio accounting (#92): `DroppedFinalLedgerCloseBackend` skips
the close of `period_end`, `ExtraLedgerSessionBackend` closes the history start before the
period. Tests register them in `windtunnel.run.backend_registry.BACKENDS`; they provide no
path beyond that.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from decimal import Decimal
from typing import cast

from windtunnel.backends.native import NativeBackend
from windtunnel.engine import DecisionPipeline
from windtunnel.kernel import CostKind, FillSlot, Instrument, RunConfig, Session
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


class _MisroutedCrosses:
    """Order management with `settle_crosses` replaced; everything else delegates."""

    def __init__(self, inner: OrderManagement, times: int) -> None:
        self._inner = inner
        self._times = times

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)

    def settle_crosses(
        self,
        decision_session: Session,
        slot: FillSlot,
        reference_price: Callable[[Instrument], Decimal | None],
    ) -> None:
        for _ in range(self._times):
            self._inner.settle_crosses(decision_session, slot, reference_price)


class _DroppedFinalClose:
    """Portfolio accounting with `close_ledger` skipped for one session; everything else
    delegates."""

    def __init__(self, inner: PortfolioAccounting, skipped: Session) -> None:
        self._inner = inner
        self._skipped = skipped

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)

    def close_ledger(self, session: Session) -> None:
        if session != self._skipped:
            self._inner.close_ledger(session)


class _MisroutingBackend(NativeBackend):
    TIMES = 1
    WRAPPER: type[_Misrouting] | type[_MisroutedCrosses] = _Misrouting

    def run(
        self,
        config: RunConfig,
        snapshot: Snapshot,
        pipeline: DecisionPipeline,
        accounting: PortfolioAccounting,
        order_management: OrderManagement,
    ) -> None:
        misrouting = cast(OrderManagement, self.WRAPPER(order_management, self.TIMES))
        super().run(config, snapshot, pipeline, accounting, misrouting)


class DroppedCommissionBackend(_MisroutingBackend):
    """Never passes a fill's commission on to Order management."""

    TIMES = 0


class DoubledCommissionBackend(_MisroutingBackend):
    """Passes each fill's commission on to Order management twice."""

    TIMES = 2


class DroppedCrossSettlementBackend(_MisroutingBackend):
    """Never triggers the settlement of a decision's internal crosses."""

    TIMES = 0
    WRAPPER = _MisroutedCrosses


class DoubledCrossSettlementBackend(_MisroutingBackend):
    """Triggers the settlement of each decision's internal crosses twice."""

    TIMES = 2
    WRAPPER = _MisroutedCrosses


class DroppedFinalLedgerCloseBackend(NativeBackend):
    """Never closes the ledger rows of `period_end`."""

    def run(
        self,
        config: RunConfig,
        snapshot: Snapshot,
        pipeline: DecisionPipeline,
        accounting: PortfolioAccounting,
        order_management: OrderManagement,
    ) -> None:
        dropped = cast(PortfolioAccounting, _DroppedFinalClose(accounting, config.period_end))
        super().run(
            config, snapshot, pipeline, accounting=dropped, order_management=order_management
        )


class ExtraLedgerSessionBackend(NativeBackend):
    """Marks and closes the history start (no marks, no positions) before the native loop."""

    def run(
        self,
        config: RunConfig,
        snapshot: Snapshot,
        pipeline: DecisionPipeline,
        accounting: PortfolioAccounting,
        order_management: OrderManagement,
    ) -> None:
        accounting.mark_to_market(config.history_start, {}, {})
        accounting.close_ledger(config.history_start)
        super().run(config, snapshot, pipeline, accounting, order_management)
