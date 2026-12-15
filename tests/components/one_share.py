"""A Portfolio construction that sizes without prices (ADR 0007, Test components).

It lets a test hold a position in an instrument that has no close (#55). Stage 1 subset:
`open` records only.
"""

from __future__ import annotations

from collections.abc import Mapping

from windtunnel.decision_pipeline import Target
from windtunnel.kernel import ParamValue, PortfolioView
from windtunnel.strategy_interface import (
    DataView,
    IntentBook,
    IntentKey,
    OpenIntent,
    RejectedUnsizable,
    UpdateIntent,
)


class OneShare:
    """Sizes every leg to one share in the direction of its weight; no parameters."""

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        if params:
            raise ValueError(f"OneShare takes no parameters, got {sorted(params)}")
        return {}

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        self.normalize_params(params)

    def size(
        self,
        intents: Mapping[IntentKey, OpenIntent | UpdateIntent],
        data_view: DataView,
        portfolio_view: PortfolioView,
        intent_books: Mapping[str, IntentBook],
    ) -> Mapping[IntentKey, Target | RejectedUnsizable]:
        return {
            key: Target({leg.instrument: 1 if leg.weight > 0 else -1 for leg in intent.legs})
            for key, intent in intents.items()
        }
