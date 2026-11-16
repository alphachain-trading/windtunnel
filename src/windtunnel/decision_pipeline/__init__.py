"""`windtunnel.decision_pipeline`, ADR 0008 row "Decision pipeline".

See docs/adr/0008-architecture.md
"""

from windtunnel.decision_pipeline.interfaces import PortfolioConstruction, RiskManager
from windtunnel.decision_pipeline.netting import net
from windtunnel.decision_pipeline.pipeline import DecisionPipeline
from windtunnel.decision_pipeline.proposals import (
    Fate,
    LegQuantity,
    Passed,
    ProposedOrder,
    RejectedUnsizable,
    RiskDecision,
    Scaled,
    StrategyRecord,
    Target,
    Vetoed,
)

__all__ = [
    "DecisionPipeline",
    "Fate",
    "LegQuantity",
    "Passed",
    "PortfolioConstruction",
    "ProposedOrder",
    "RejectedUnsizable",
    "RiskDecision",
    "RiskManager",
    "Scaled",
    "StrategyRecord",
    "Target",
    "Vetoed",
    "net",
]
