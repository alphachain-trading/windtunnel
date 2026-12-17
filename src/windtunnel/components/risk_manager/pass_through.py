"""PassThrough, a Risk manager that passes every order needing a decision (ADR 0003, Stage 1)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from windtunnel.decision_pipeline import ProposedOrder
from windtunnel.kernel import ParamValue, PortfolioView
from windtunnel.strategy_interface import DataView, IntentBook, IntentKey, Passed, Scaled, Vetoed


class PassThrough:
    """Passes every proposed order that needs a decision. It has no parameters."""

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        if params:
            raise ValueError(f"PassThrough takes no parameters, got {sorted(params)}")
        return {}

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        self.normalize_params(params)

    def review(
        self,
        proposed_orders: Sequence[ProposedOrder],
        data_view: DataView,
        portfolio_view: PortfolioView,
        intent_books: Mapping[str, IntentBook],
    ) -> Mapping[IntentKey, Passed | Scaled | Vetoed]:
        # Opens and non-reducing updates only; closes and reducing updates get no
        # decision (ADR 0003).
        return {
            (p.strategy_id, p.intent.intent_id): Passed()
            for p in proposed_orders
            if p.needs_decision
        }
