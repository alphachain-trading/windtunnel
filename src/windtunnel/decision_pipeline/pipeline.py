"""The decision pipeline of one run (ADR 0003, Pipeline; ADR 0005, In the pipeline).

Strategy → intents → Portfolio construction → proposed orders → Risk manager → netting
→ orders. Stage 1 subset (#53): `open` only; a rejection, a scale or a veto fails the
run (#59); opposite allocations on one instrument, and any order with more than one
market allocation, fail the run (#61).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

from windtunnel.decision_pipeline.portfolio_construction import PortfolioConstruction, Target
from windtunnel.decision_pipeline.risk_manager import ProposedOrder, RiskManager
from windtunnel.kernel import Instrument, Order, PortfolioView, Session
from windtunnel.order_management import Allocation, OrderManagement
from windtunnel.strategy_interface import (
    INTENT_TYPES,
    DataView,
    DecisionContext,
    Intent,
    IntentKey,
    NoOpTraceSink,
    OpenIntent,
    Passed,
    RefitContext,
    RejectedUnsizable,
    Strategy,
)


class DecisionPipelineError(RuntimeError):
    """A strategy or component broke the pipeline's contract; the run fails."""


class DecisionPipeline:
    """Implements the Engine's `DecisionPipeline` for one strategy."""

    def __init__(
        self,
        strategy_id: str,
        strategy: Strategy,
        universe: tuple[Instrument, ...],
        portfolio_construction: PortfolioConstruction,
        risk_manager: RiskManager,
        order_management: OrderManagement,
    ) -> None:
        self._strategy_id = strategy_id
        self._strategy = strategy
        self._universe = universe
        self._portfolio_construction = portfolio_construction
        self._risk_manager = risk_manager
        self._order_management = order_management
        self._used_keys: set[IntentKey] = set()

    def refit(self, session: Session, data_view: DataView) -> None:
        ctx = RefitContext(session=session, universe=self._universe, data_view=data_view)
        # A refit never produces intents (ADR 0005); anything returned is a strategy bug.
        returned = self._strategy.refit(ctx)  # type: ignore[func-returns-value]  # checked
        if returned is not None:
            raise DecisionPipelineError(f"refit must return None, got {returned!r}")

    def decide(
        self, session: Session, data_view: DataView, portfolio_view: PortfolioView
    ) -> Sequence[Order]:
        ctx = DecisionContext(
            session=session,
            universe=self._universe,
            data_view=data_view,
            trace_sink=NoOpTraceSink(),
            trace_enabled=False,
        )
        intents = self._keyed(self._strategy.decide(ctx))
        if not intents:
            return ()
        targets = self._size(intents, data_view, portfolio_view)
        proposed_orders = [
            # Filled quantity is zero before an `open` (ADR 0003).
            ProposedOrder(self._strategy_id, intent, targets[key], dict(targets[key].quantities))
            for key, intent in intents.items()
        ]
        self._review(proposed_orders, data_view, portfolio_view)
        return self._net(session, proposed_orders)

    def _keyed(self, intents: Sequence[Intent]) -> dict[IntentKey, OpenIntent]:
        keyed: dict[IntentKey, OpenIntent] = {}
        for intent in intents:
            if not isinstance(intent, INTENT_TYPES):
                raise DecisionPipelineError(f"decide returned a non-intent: {intent!r}")
            key = (self._strategy_id, intent.intent_id)
            if key in keyed:
                raise DecisionPipelineError(f"more than one record for intent {key} in a decision")
            if not isinstance(intent, OpenIntent):
                raise DecisionPipelineError(f"lifecycle {intent.lifecycle!r} is not supported yet")
            if key in self._used_keys:
                raise DecisionPipelineError(f"open of intent {key}, whose ID was already used")
            self._check_open(key, intent)
            keyed[key] = intent
        self._used_keys.update(keyed)
        return keyed

    def _check_open(self, key: IntentKey, intent: OpenIntent) -> None:
        # ADR 0005, Failures: an invalid intent is a strategy bug and fails the run.
        if not isinstance(intent.intent_id, str) or not intent.intent_id:
            raise DecisionPipelineError(f"intent ID must be a non-empty str: {key}")
        if not intent.legs:
            raise DecisionPipelineError(f"intent {key} has no legs")
        instruments = [leg.instrument for leg in intent.legs]
        unknown = sorted(set(instruments) - set(self._universe))
        if unknown:
            raise DecisionPipelineError(f"intent {key} has legs outside the universe: {unknown}")
        if len(set(instruments)) != len(instruments):
            raise DecisionPipelineError(f"intent {key} has two legs on one instrument")
        weights = [leg.weight for leg in intent.legs]
        if not all(math.isfinite(w) for w in weights) or all(w == 0 for w in weights):
            raise DecisionPipelineError(f"intent {key} has non-finite or all-zero weights")
        if not math.isfinite(intent.strength) or intent.strength <= 0:
            raise DecisionPipelineError(f"intent {key} has strength {intent.strength!r}; need > 0")

    def _size(
        self,
        intents: Mapping[IntentKey, OpenIntent],
        data_view: DataView,
        portfolio_view: PortfolioView,
    ) -> Mapping[IntentKey, Target]:
        sized = self._portfolio_construction.size(intents, data_view, portfolio_view)
        if set(sized) != set(intents):
            raise DecisionPipelineError(
                f"Portfolio construction returned keys {sorted(sized)}, expected {sorted(intents)}"
            )
        targets: dict[IntentKey, Target] = {}
        for key, result in sized.items():
            if isinstance(result, RejectedUnsizable):
                raise DecisionPipelineError(
                    f"intent {key} rejected as unsizable ({result.reason}); rejections are #59"
                )
            legs = {leg.instrument for leg in intents[key].legs}
            if set(result.quantities) != legs:
                raise DecisionPipelineError(f"target of {key} does not cover exactly its legs")
            targets[key] = result
        return targets

    def _review(
        self,
        proposed_orders: Sequence[ProposedOrder],
        data_view: DataView,
        portfolio_view: PortfolioView,
    ) -> None:
        fates = self._risk_manager.review(proposed_orders, data_view, portfolio_view)
        # One fate per `open` and non-reducing `update` (ADR 0003); Stage 1 has opens only.
        expected = {(p.strategy_id, p.intent.intent_id) for p in proposed_orders}
        if set(fates) != expected:
            raise DecisionPipelineError(
                f"Risk manager returned fates for {sorted(fates)}, expected {sorted(expected)}"
            )
        for key, fate in fates.items():
            if not isinstance(fate, Passed):
                raise DecisionPipelineError(
                    f"fate {fate!r} of intent {key}: scaling and veto are #59"
                )

    def _net(self, session: Session, proposed_orders: Sequence[ProposedOrder]) -> list[Order]:
        # With every fate `passed`, the end state is the target, and netting receives end
        # state minus filled, which here equals the proposed order (ADR 0003).
        by_instrument: dict[Instrument, list[Allocation]] = {}
        for proposed in proposed_orders:
            for instrument, quantity in proposed.quantities.items():
                if quantity != 0:
                    by_instrument.setdefault(instrument, []).append(
                        Allocation(
                            proposed.strategy_id, proposed.intent.intent_id, instrument, quantity
                        )
                    )
        orders = []
        for instrument in sorted(by_instrument):
            allocations = by_instrument[instrument]
            if len({a.quantity > 0 for a in allocations}) > 1:
                raise DecisionPipelineError(
                    f"opposite allocations on {instrument} need an internal cross (#61)"
                )
            if len(allocations) > 1:
                # Until #61 an order has exactly one market allocation, which takes all
                # commission lines; the pro-rata commission split is #61.
                raise DecisionPipelineError(
                    f"{len(allocations)} market allocations on {instrument} in one order: "
                    "the commission split is #61"
                )
            orders.append(self._order_management.place_order(session, instrument, allocations))
        return orders
