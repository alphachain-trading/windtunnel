"""`windtunnel.strategy_interface`, ADR 0008 row "Strategy interface".

See docs/adr/0008-architecture.md
"""

from windtunnel.strategy_interface.data_view import BarField, DataView
from windtunnel.strategy_interface.decision_context import DecisionContext
from windtunnel.strategy_interface.fate import Fate, Passed, RejectedUnsizable, Scaled, Vetoed
from windtunnel.strategy_interface.intent import Intent, IntentKey, Leg, Lifecycle
from windtunnel.strategy_interface.price_basis import PriceBasis
from windtunnel.strategy_interface.refit_context import RefitContext
from windtunnel.strategy_interface.strategy import Strategy

__all__ = [
    "BarField",
    "DataView",
    "DecisionContext",
    "Fate",
    "Intent",
    "IntentKey",
    "Leg",
    "Lifecycle",
    "Passed",
    "PriceBasis",
    "RefitContext",
    "RejectedUnsizable",
    "Scaled",
    "Strategy",
    "Vetoed",
]
