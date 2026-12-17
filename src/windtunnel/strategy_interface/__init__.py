"""`windtunnel.strategy_interface`, ADR 0008 row "Strategy interface".

See docs/adr/0008-architecture.md
"""

from windtunnel.kernel import Lifecycle
from windtunnel.strategy_interface.cost_estimate import CostEstimate, RoundTripEstimate
from windtunnel.strategy_interface.data_view import BarField, DataView, DividendEvent, SplitEvent
from windtunnel.strategy_interface.decision_context import DecisionContext
from windtunnel.strategy_interface.decision_prices import decision_closes
from windtunnel.strategy_interface.fate import Fate, Passed, RejectedUnsizable, Scaled, Vetoed
from windtunnel.strategy_interface.feedback import (
    AllocationFeedback,
    Expired,
    Feedback,
    Filled,
    RecordFeedback,
)
from windtunnel.strategy_interface.intent import (
    INTENT_TYPES,
    CloseIntent,
    Intent,
    IntentKey,
    Leg,
    OpenIntent,
    UpdateIntent,
)
from windtunnel.strategy_interface.intent_book import (
    IntentBook,
    IntentBookEntry,
    IntentBookLeg,
    IntentPnl,
)
from windtunnel.strategy_interface.price_basis import PriceBasis
from windtunnel.strategy_interface.refit_context import RefitContext
from windtunnel.strategy_interface.status import IntentStatus
from windtunnel.strategy_interface.strategy import Strategy
from windtunnel.strategy_interface.trace import TraceScalar, TraceSink

__all__ = [
    "INTENT_TYPES",
    "AllocationFeedback",
    "BarField",
    "CloseIntent",
    "CostEstimate",
    "DataView",
    "DecisionContext",
    "DividendEvent",
    "Expired",
    "Fate",
    "Feedback",
    "Filled",
    "Intent",
    "IntentBook",
    "IntentBookEntry",
    "IntentBookLeg",
    "IntentKey",
    "IntentPnl",
    "IntentStatus",
    "Leg",
    "Lifecycle",
    "OpenIntent",
    "Passed",
    "PriceBasis",
    "RecordFeedback",
    "RefitContext",
    "RejectedUnsizable",
    "RoundTripEstimate",
    "Scaled",
    "SplitEvent",
    "Strategy",
    "TraceScalar",
    "TraceSink",
    "UpdateIntent",
    "Vetoed",
    "decision_closes",
]
