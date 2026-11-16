"""Shared functions every backend adapter calls (ADR 0008, Engine row)."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal

from windtunnel.engine.interface import DataViews, DecisionPipeline
from windtunnel.kernel import FillConvention, FillSlot, Instrument, Order, Session
from windtunnel.order_management import OrderManagement
from windtunnel.portfolio_accounting import PortfolioAccounting
from windtunnel.snapshot import Snapshot
from windtunnel.strategy_interface import DataView


def data_views(
    snapshot: Snapshot,
    instruments: tuple[Instrument, ...],
    history_start: Session,
    period_end: Session,
) -> DataViews:
    """Builds the read-only arrays once; each call cuts an immutable view at a session."""
    raise NotImplementedError


def fill_slot(
    decision_session: Session,
    fill_convention: FillConvention,
    calendar: tuple[Session, ...],
) -> FillSlot:
    """The fill slot of an order from `decision_session` under `fill_convention`."""
    raise NotImplementedError


def reference_price(instrument: Instrument, slot: FillSlot, data_view: DataView) -> Decimal | None:
    """The price field the fill convention selects at the fill slot, as a price; `None` if
    missing. `data_view` must have its cutoff at or after the fill slot's session."""
    raise NotImplementedError


def run_reference_loop(
    *,
    sessions: tuple[Session, ...],
    period_end: Session,
    fill_convention: FillConvention,
    data_views: DataViews,
    pipeline: DecisionPipeline,
    portfolio_accounting: PortfolioAccounting,
    order_management: OrderManagement,
    fill_price: Callable[[Order, Decimal], Decimal],
) -> None:
    """The reference session loop; `fill_price` maps an order and its reference price to
    the backend's fill price."""
    raise NotImplementedError
