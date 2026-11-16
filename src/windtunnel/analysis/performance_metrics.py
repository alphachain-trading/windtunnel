"""Artifact kind `performance_metrics`, version 1 (ADR 0006, Artifacts, Stage 1 metric)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Final

PERFORMANCE_METRICS_VERSION: Final = 1


@dataclass(frozen=True, slots=True)
class PerformanceMetrics:
    """`total_net_pnl`: cash + sum(quantity * mark price) of the last session - initial capital."""

    total_net_pnl: Decimal


def performance_metrics(run_dir: Path) -> PerformanceMetrics:
    """Compute the metrics from the stored run result in `run_dir`."""
    raise NotImplementedError("#53: implemented in the Analysis commit")
