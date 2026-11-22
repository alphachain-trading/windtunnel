"""`windtunnel.analysis`, ADR 0008 row "Analysis".

See docs/adr/0008-architecture.md
"""

from windtunnel.analysis.errors import AnalysisError
from windtunnel.analysis.per_intent_pnl import (
    PER_INTENT_PNL_VERSION,
    PerIntentPnlRow,
    read_per_intent_pnl,
)
from windtunnel.analysis.performance_metrics import (
    PERFORMANCE_METRICS_VERSION,
    PerformanceMetrics,
    read_performance_metrics,
)
from windtunnel.analysis.run_analysis import analyse_run

__all__ = [
    "PERFORMANCE_METRICS_VERSION",
    "PER_INTENT_PNL_VERSION",
    "AnalysisError",
    "PerIntentPnlRow",
    "PerformanceMetrics",
    "analyse_run",
    "read_per_intent_pnl",
    "read_performance_metrics",
]
