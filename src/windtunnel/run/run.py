"""The Run layer's entry point (ADR 0008, Wiring)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from windtunnel.analysis import PerformanceMetrics
from windtunnel.kernel import RunConfig


@dataclass(frozen=True, slots=True)
class CompletedRun:
    """What Run returns: where the run result is stored and its performance metrics."""

    run_id: str
    run_dir: Path
    performance_metrics: PerformanceMetrics


def run(config: RunConfig, *, data_root: Path | None = None) -> CompletedRun:
    """Execute one run config and store its run result under `<data root>/runs/`.

    `data_root` wins over `WINDTUNNEL_DATA` (ADR 0002, Data root). Components are
    loaded by import path and constructed as `Class(params)`.
    """
    raise NotImplementedError("#53: implemented in the Run commit")
