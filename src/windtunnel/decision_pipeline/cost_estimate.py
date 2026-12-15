"""The pre-trade cost estimate the pipeline builds per decision (ADR 0005, Shape of a
strategy; glossary: Cost estimate)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from decimal import Decimal
from types import MappingProxyType
from typing import Final, Protocol

from windtunnel.decision_pipeline.portfolio_construction import PortfolioConstruction, Target
from windtunnel.decision_pipeline.sizing_checks import check_sized
from windtunnel.kernel import Instrument, PortfolioView, price_from_float
from windtunnel.strategy_interface import (
    BarField,
    DataView,
    IntentBook,
    Leg,
    OpenIntent,
    RejectedUnsizable,
    RoundTripEstimate,
)

# The intent ID of the hypothetical `open` the estimate sizes. It never reaches the audit
# trail, the intent book or Order management.
COST_ESTIMATE_INTENT_ID: Final = "<cost estimate>"


class RoundTripCostFunction(Protocol):
    """The round-trip cost of signed `quantities` at `reference_prices`, in currency.

    Run builds it from the run's commission, slippage and borrow (the same instances it
    gives Portfolio accounting and the backend); `decision_pipeline` may not import the
    Cost model.
    """

    def __call__(
        self,
        quantities: Mapping[Instrument, int],
        reference_prices: Mapping[Instrument, Decimal],
        holding_days: int,
    ) -> Decimal: ...


class PipelineCostEstimate:
    """Implements `CostEstimate` for one decision.

    Sizes against `PortfolioView(cash=initial_capital, positions={})` and an empty intent
    book (the strategy's ID with no intents), never the decision's real portfolio view or
    intent book. Nothing is computed before `round_trip` is called, and
    nothing is recorded: Portfolio construction is pure (ADR 0003).
    """

    def __init__(
        self,
        strategy_id: str,
        portfolio_construction: PortfolioConstruction,
        round_trip_cost: RoundTripCostFunction,
        initial_capital: Decimal,
        data_view: DataView,
    ) -> None:
        self._strategy_id = strategy_id
        self._portfolio_construction = portfolio_construction
        self._round_trip_cost = round_trip_cost
        self._empty_view = PortfolioView(cash=initial_capital, positions={})
        self._empty_books: Mapping[str, IntentBook] = MappingProxyType(
            {strategy_id: MappingProxyType({})}
        )
        self._data_view = data_view

    def round_trip(
        self, legs: Sequence[Leg], holding_days: int
    ) -> RoundTripEstimate | RejectedUnsizable:
        """Each call sizes `legs` anew. "At most one call per decision" holds because the
        strategy calls it at most once per decision (one `cost_filter`), not because the
        estimate caches."""
        key = (self._strategy_id, COST_ESTIMATE_INTENT_ID)
        intents = {key: OpenIntent(COST_ESTIMATE_INTENT_ID, tuple(legs), 1.0, None)}
        sized = check_sized(
            self._portfolio_construction.size(
                intents, self._data_view, self._empty_view, self._empty_books
            ),
            intents,
        )
        result = sized[key]
        if isinstance(result, RejectedUnsizable):
            return result
        assert isinstance(result, Target)  # check_sized: a target or a rejection
        # The decision-time price EqualSize sizes at: the last close of the data view.
        instruments = list(result.quantities)
        closes = self._data_view.bars(BarField.CLOSE, instruments, lookback=1)
        # A target for legs without a close is unsizable here, with EqualSize's reasons
        # (D10 on #297).
        if closes.shape[0] == 0:
            return RejectedUnsizable("no session in the data view")
        prices: dict[Instrument, Decimal] = {}
        for instrument, close in zip(instruments, closes[-1], strict=True):
            if math.isnan(close):
                return RejectedUnsizable(f"no close for {instrument} at decision time")
            prices[instrument] = price_from_float(float(close))
        gross = sum(
            (
                abs(quantity) * prices[instrument]
                for instrument, quantity in result.quantities.items()
            ),
            Decimal(0),
        )
        cost = self._round_trip_cost(result.quantities, prices, holding_days)
        return RoundTripEstimate(cost=cost, gross_notional=gross)
