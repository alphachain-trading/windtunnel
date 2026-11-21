"""PassThrough, Stage 1's Risk manager (ADR 0003, Stage 1)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from windtunnel.decision_pipeline import ProposedOrder
from windtunnel.kernel import ParamValue, PortfolioView
from windtunnel.strategy_interface import DataView, IntentKey, Passed, Scaled, Vetoed


class PassThrough:
    """Passes every intent. It has no parameters."""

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
    ) -> Mapping[IntentKey, Passed | Scaled | Vetoed]:
        # Stage 1 has `open` records only; #59 restricts this to opens and non-reducing updates.
        return {(p.strategy_id, p.intent.intent_id): Passed() for p in proposed_orders}
