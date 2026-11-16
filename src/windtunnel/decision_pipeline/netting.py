"""Netting (ADR 0003, Netting): end state minus filled → allocations."""

from __future__ import annotations

from collections.abc import Sequence

from windtunnel.decision_pipeline.proposals import LegQuantity, StrategyRecord
from windtunnel.order_management import Allocation


def net(changes: Sequence[tuple[StrategyRecord, Sequence[LegQuantity]]]) -> list[Allocation]:
    """Allocations per instrument, in processing order.

    Stage 1 (#53): market allocations only; opposite allocations on one instrument fail
    the run (#61 adds internal crosses).
    """
    raise NotImplementedError
