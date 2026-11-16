"""Artifact kind `performance_metrics`, version 1 (ADR 0006, Artifacts, Stage 1 metric).

#53 computes the metrics from the stored run result and returns them; writing them as
an artifact is #65 (decision on #53).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Final

from windtunnel.persistence import read_run_result

PERFORMANCE_METRICS_VERSION: Final = 1


class AnalysisError(RuntimeError):
    """A stored run result cannot be analysed."""


@dataclass(frozen=True, slots=True)
class PerformanceMetrics:
    """`total_net_pnl`: cash + sum(quantity * mark price) of the last session - initial capital."""

    total_net_pnl: Decimal


def performance_metrics(run_dir: Path) -> PerformanceMetrics:
    """Compute the metrics from the stored run result in `run_dir`."""
    stored = read_run_result(run_dir)
    ledger_cash = stored.tables.ledger_cash
    if not ledger_cash:
        raise AnalysisError(f"{run_dir}: ledger_cash is empty")
    last = max(row.session for row in ledger_cash)
    cash = next(row.cash for row in ledger_cash if row.session == last)
    market_value = sum(
        (
            row.quantity * row.mark_price
            for row in stored.tables.ledger_positions
            if row.session == last
        ),
        start=Decimal(0),
    )
    capital = stored.run_config["initial_capital"]
    amount = capital.get("amount") if isinstance(capital, dict) else None
    if not isinstance(amount, str):
        raise AnalysisError(f"{run_dir}: run_config.json has no initial capital amount")
    return PerformanceMetrics(total_net_pnl=cash + market_value - Decimal(amount))
