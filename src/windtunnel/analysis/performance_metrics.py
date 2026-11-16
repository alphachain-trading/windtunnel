"""The `performance_metrics` artifact (ADR 0006, Stage 1 metric)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

PERFORMANCE_METRICS_VERSION = 1


@dataclass(frozen=True, slots=True)
class PerformanceMetrics:
    total_net_pnl: Decimal


def performance_metrics(base: Path, run_id: str) -> PerformanceMetrics:
    """Computes the metrics from the stored run result and writes the artifact."""
    raise NotImplementedError
