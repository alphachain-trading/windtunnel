"""Backends that misroute what a backend reports to the engine's components (ADR 0007, Test
components; D12 on #60).

Each is the native backend with one fault in what it reports to a component, so tests
can drive the guards through Run. Towards Order management: `DroppedCommissionBackend` never
reports a fill's commission lines, `DoubledCommissionBackend` reports them twice;
`DroppedCrossSettlementBackend` never triggers the settlement of internal crosses,
`DoubledCrossSettlementBackend` triggers it twice (D1 on #61),
`EarlyCrossSettlementBackend` settles a decision's crosses before the decision is taken
(#118). Towards the decision pipeline and Order management's audit trail:
`DoubledDecisionBackend` decides twice in one session (#118). Towards Portfolio
accounting, which Run's ledger check catches (#92): `DroppedFinalLedgerCloseBackend` skips
the close of `period_end`, `ExtraLedgerSessionBackend` closes the history start before the
period. Towards the result tables, which Run's session check catches (#254): the native
loop expires an order whose fill slot lies after `period_end` with `fill_session` None;
`LateFillBackend` (and `ReversedLateFillBackend`, which books in reverse session order)
instead books such a fill in the first session after `period_end` (fill, order, allocation
and cost line rows), `LateMarkBackend` marks that session (borrow and dividend lines, no
ledger row), `LateDecisionBackend` decides in each session after `period_end` and then
expires the orders "after end of period" itself (decision-session rows only). Tests
register them in `windtunnel.run.backend_registry.BACKENDS`; they provide no path beyond
that.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import ClassVar, cast

from windtunnel.backends.native import NativeBackend
from windtunnel.engine import DecisionPipeline, data_view, load_market_data, mark_prices
from windtunnel.kernel import (
    CostKind,
    ExpiryReason,
    FillSlot,
    Instrument,
    Order,
    PriceField,
    RunConfig,
    Session,
)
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


class _SkippedLedgerClose:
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


class _EarlySettlement:
    """Decision pipeline that settles each decision's crosses before deciding it;
    everything else delegates."""

    def __init__(
        self, inner: DecisionPipeline, order_management: OrderManagement, price_field: PriceField
    ) -> None:
        self._inner = inner
        self._order_management = order_management
        self._price_field = price_field

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)

    def decide(self, session: Session, *args: object) -> Sequence[Order]:
        self._order_management.settle_crosses(
            session, FillSlot(session, self._price_field), lambda _: None
        )
        return self._inner.decide(session, *args)  # type: ignore[arg-type]  # delegating wrapper


class EarlyCrossSettlementBackend(NativeBackend):
    """Settles each decision's internal crosses before the decision is taken."""

    def run(
        self,
        config: RunConfig,
        snapshot: Snapshot,
        pipeline: DecisionPipeline,
        accounting: PortfolioAccounting,
        order_management: OrderManagement,
    ) -> None:
        early = _EarlySettlement(pipeline, order_management, config.fill_convention.price_field)
        super().run(config, snapshot, cast(DecisionPipeline, early), accounting, order_management)


class _DoubledDecision:
    """Decision pipeline whose `decide` runs twice in the second session it decides;
    everything else delegates."""

    def __init__(self, inner: DecisionPipeline) -> None:
        self._inner = inner
        self._sessions: list[Session] = []

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)

    def decide(self, session: Session, *args: object) -> list[Order]:
        self._sessions.append(session)
        orders = list(self._inner.decide(session, *args))  # type: ignore[arg-type]  # delegating wrapper
        if len(self._sessions) == 2:
            orders += self._inner.decide(session, *args)  # type: ignore[arg-type]  # delegating wrapper
        return orders


class DoubledDecisionBackend(NativeBackend):
    """Calls the decision pipeline twice in the second session it decides."""

    def run(
        self,
        config: RunConfig,
        snapshot: Snapshot,
        pipeline: DecisionPipeline,
        accounting: PortfolioAccounting,
        order_management: OrderManagement,
    ) -> None:
        doubled = cast(DecisionPipeline, _DoubledDecision(pipeline))
        super().run(config, snapshot, doubled, accounting, order_management)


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
        dropped = cast(PortfolioAccounting, _SkippedLedgerClose(accounting, config.period_end))
        super().run(config, snapshot, pipeline, dropped, order_management)


class ExtraLedgerSessionBackend(NativeBackend):
    """Marks and closes the history start (empty marks, no positions) before the native loop."""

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


def _sessions_after_period_end(config: RunConfig, snapshot: Snapshot) -> list[Session]:
    calendar = cast("list[date]", snapshot.calendar.column("session").to_pylist())
    return [Session(s) for s in calendar if s > config.period_end]


class _RecordingPipeline:
    """Decision pipeline that remembers the orders `decide` returns; everything else
    delegates."""

    def __init__(self, inner: DecisionPipeline) -> None:
        self._inner = inner
        self.orders: dict[int, Order] = {}

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)

    def decide(self, *args: object, **kwargs: object) -> list[Order]:
        orders = cast("list[Order]", self._inner.decide(*args, **kwargs))  # type: ignore[arg-type]  # delegating wrapper
        for order in orders:
            self.orders[order.order_id] = order
        return orders


class _DeferredExpiry:
    """Order management that holds back the expiries "after end of period" (their order
    IDs, in call order); everything else delegates."""

    def __init__(self, inner: OrderManagement) -> None:
        self._inner = inner
        self.deferred: list[int] = []

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)

    def record_expiry(
        self,
        order_id: int,
        fill_session: Session | None,
        price_field: PriceField,
        reason: ExpiryReason,
    ) -> None:
        if reason is ExpiryReason.AFTER_END_OF_PERIOD:
            self.deferred.append(order_id)
        else:
            self._inner.record_expiry(order_id, fill_session, price_field, reason)


class LateFillBackend(NativeBackend):
    """Books the orders that expire "after end of period" as fills, after the final close:
    in the first session after `period_end` (the next one in the calendar), at the
    snapshot's constant prices (AAA 10, BBB 20) without slippage, with the run's commission."""

    PRICES: ClassVar[Mapping[str, Decimal]] = {
        "AAA": Decimal("10.000000"),
        "BBB": Decimal("20.000000"),
    }

    def _fill_sessions(self, late: list[Session], orders: int) -> list[Session]:
        """The session of each deferred order: the first one after `period_end`."""
        return late[:1] * orders

    def run(
        self,
        config: RunConfig,
        snapshot: Snapshot,
        pipeline: DecisionPipeline,
        accounting: PortfolioAccounting,
        order_management: OrderManagement,
    ) -> None:
        recording = _RecordingPipeline(pipeline)
        deferring = _DeferredExpiry(order_management)
        super().run(
            config,
            snapshot,
            cast(DecisionPipeline, recording),
            accounting,
            cast(OrderManagement, deferring),
        )
        late = _sessions_after_period_end(config, snapshot)
        sessions = self._fill_sessions(late, len(deferring.deferred))
        for order_id, session in zip(deferring.deferred, sessions, strict=True):
            order = recording.orders[order_id]
            price = self.PRICES[order.instrument]
            fill = order_management.record_fill(
                order_id, session, config.fill_convention.price_field, order.quantity, price, price
            )
            lines = accounting.book_fill(fill)
            order_management.record_commission(fill.fill_id, lines)


class ReversedLateFillBackend(LateFillBackend):
    """`LateFillBackend` booking the first deferred order in the last session of the
    calendar, the next one in the session before, and so on (needs exactly as many sessions after
    `period_end` as deferred orders)."""

    def _fill_sessions(self, late: list[Session], orders: int) -> list[Session]:
        return late[::-1]


class LateMarkBackend(NativeBackend):
    """Marks the first session after `period_end` with a dividend of 0.50 on AAA, without
    closing its ledger rows: borrow and dividend lines, no `ledger_cash` row."""

    def run(
        self,
        config: RunConfig,
        snapshot: Snapshot,
        pipeline: DecisionPipeline,
        accounting: PortfolioAccounting,
        order_management: OrderManagement,
    ) -> None:
        super().run(config, snapshot, pipeline, accounting, order_management)
        late = _sessions_after_period_end(config, snapshot)
        accounting.mark_to_market(late[0], {}, {Instrument("AAA"): Decimal("0.500000")})


class LateDecisionBackend(NativeBackend):
    """Decides in each session after `period_end`, then expires the orders and crosses
    "after end of period" itself: decision-session rows after `period_end`, no fill, no
    booking."""

    def run(
        self,
        config: RunConfig,
        snapshot: Snapshot,
        pipeline: DecisionPipeline,
        accounting: PortfolioAccounting,
        order_management: OrderManagement,
    ) -> None:
        super().run(config, snapshot, pipeline, accounting, order_management)
        for session in _sessions_after_period_end(config, snapshot):
            view = data_view(
                load_market_data(snapshot, config.instruments, config.history_start, session),
                session,
            )
            orders = pipeline.decide(session, view, accounting.portfolio_view(), mark_prices(view))
            order_management.expire_crosses(session)
            for order in orders:
                order_management.record_expiry(
                    order.order_id,
                    None,
                    config.fill_convention.price_field,
                    ExpiryReason.AFTER_END_OF_PERIOD,
                )
