"""Artifact kind `performance_metrics`, version 1 (ADR 0006, Artifacts, Stage 1 metric).

One row: `total_net_pnl` at decimal128(38, 6), exact and not rounded (D9 on #65).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Final, cast

from windtunnel.analysis.artifacts import read_current
from windtunnel.analysis.errors import AnalysisError
from windtunnel.persistence import ArtifactColumnType, StoredRunResult

PERFORMANCE_METRICS_KIND: Final = "performance_metrics"
PERFORMANCE_METRICS_VERSION: Final = 1

COLUMNS: Final = (("total_net_pnl", ArtifactColumnType.DECIMAL_SCALE_6),)


@dataclass(frozen=True, slots=True)
class PerformanceMetrics:
    """`total_net_pnl`: cash + sum(quantity * mark price) of the last session - initial capital."""

    total_net_pnl: Decimal


def performance_metrics(stored: StoredRunResult, run_dir: Path) -> PerformanceMetrics:
    """Compute the metrics from the stored run result read from `run_dir`."""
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


def to_artifact_rows(metrics: PerformanceMetrics) -> tuple[dict[str, object], ...]:
    return ({"total_net_pnl": metrics.total_net_pnl},)


def read_performance_metrics(run_dir: Path) -> PerformanceMetrics:
    """`performance_metrics` of the stored run in `run_dir`; a missing or stale version
    fails with `AnalysisError`."""
    (row,) = read_current(run_dir, PERFORMANCE_METRICS_KIND, PERFORMANCE_METRICS_VERSION, COLUMNS)
    return PerformanceMetrics(total_net_pnl=cast(Decimal, row["total_net_pnl"]))
