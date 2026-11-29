"""What Run calls after persisting (ADR 0006, Per-intent PnL; ADR 0008, Wiring)."""

from __future__ import annotations

from pathlib import Path

from windtunnel.analysis import equity_curve as ec
from windtunnel.analysis import per_intent_pnl as pip
from windtunnel.analysis import performance_metrics as pm
from windtunnel.analysis.artifacts import store_artifact
from windtunnel.persistence import ArtifactManifest, read_run_result


def analyse_run(run_dir: Path) -> pm.PerformanceMetrics:
    """Compute every artifact kind from the stored run result in `run_dir` and store its
    current version, reusing an equal existing one (D4, D10 on #65); return the
    performance metrics, which equal the stored ones."""
    stored = read_run_result(run_dir)
    metrics = pm.performance_metrics(stored, run_dir)
    store_artifact(
        run_dir,
        ArtifactManifest(
            pm.PERFORMANCE_METRICS_KIND, pm.PERFORMANCE_METRICS_VERSION, stored.fingerprint
        ),
        pm.COLUMNS,
        pm.to_artifact_rows(metrics),
    )
    store_artifact(
        run_dir,
        ArtifactManifest(pip.PER_INTENT_PNL_KIND, pip.PER_INTENT_PNL_VERSION, stored.fingerprint),
        pip.COLUMNS,
        pip.to_artifact_rows(pip.per_intent_pnl(stored.tables.allocations)),
    )
    store_artifact(
        run_dir,
        ArtifactManifest(ec.EQUITY_CURVE_KIND, ec.EQUITY_CURVE_VERSION, stored.fingerprint),
        ec.COLUMNS,
        ec.to_artifact_rows(ec.equity_curve(stored, run_dir)),
    )
    return metrics
