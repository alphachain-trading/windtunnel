"""`windtunnel.analysis`, ADR 0008 row "Analysis".

See docs/adr/0008-architecture.md
"""

from windtunnel.analysis.equity_curve import (
    EQUITY_CURVE_VERSION,
    EquityCurveRow,
    initial_capital,
    read_equity_curve,
)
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
from windtunnel.analysis.trades import TRADES_VERSION, TradeRow, read_trades

__all__ = [
    "EQUITY_CURVE_VERSION",
    "PERFORMANCE_METRICS_VERSION",
    "PER_INTENT_PNL_VERSION",
    "TRADES_VERSION",
    "AnalysisError",
    "EquityCurveRow",
    "PerIntentPnlRow",
    "PerformanceMetrics",
    "TradeRow",
    "analyse_run",
    "initial_capital",
    "read_equity_curve",
    "read_per_intent_pnl",
    "read_performance_metrics",
    "read_trades",
]
