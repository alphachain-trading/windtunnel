"""Artifact kind `performance_metrics`, version 1 (ADR 0006, Artifacts, Stage 1 metric).

One row: `total_net_pnl` at decimal128(38, 6), exact and not rounded (D9 on #65): the
equity of the last session, as in `equity_curve`, minus the initial capital.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Final, cast

from windtunnel.analysis.artifacts import read_current
from windtunnel.analysis.equity_curve import equity_curve, initial_capital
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
    if not stored.tables.ledger_cash:
        raise AnalysisError(f"{run_dir}: ledger_cash is empty")
    last = equity_curve(stored, run_dir)[-1]
    return PerformanceMetrics(total_net_pnl=last.equity - initial_capital(stored, run_dir))


def to_artifact_rows(metrics: PerformanceMetrics) -> tuple[dict[str, object], ...]:
    return ({"total_net_pnl": metrics.total_net_pnl},)


def read_performance_metrics(run_dir: Path) -> PerformanceMetrics:
    """`performance_metrics` of the stored run in `run_dir`; a missing or stale version
    fails with `AnalysisError`."""
    (row,) = read_current(run_dir, PERFORMANCE_METRICS_KIND, PERFORMANCE_METRICS_VERSION, COLUMNS)
    return PerformanceMetrics(total_net_pnl=cast(Decimal, row["total_net_pnl"]))
