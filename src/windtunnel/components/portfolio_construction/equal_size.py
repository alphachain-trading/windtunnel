"""EqualSize, Stage 1's Portfolio construction (ADR 0003, Stage 1)."""

from __future__ import annotations

import math
from collections.abc import Mapping
from decimal import ROUND_DOWN, Decimal

from windtunnel.decision_pipeline import Target
from windtunnel.kernel import (
    Instrument,
    ParamValue,
    PortfolioView,
    check_param_keys,
    decimal_param,
    price_from_float,
)
from windtunnel.strategy_interface import (
    BarField,
    DataView,
    IntentBook,
    IntentKey,
    OpenIntent,
    RejectedUnsizable,
    UpdateIntent,
)


class EqualSize:
    """Sizes every target to the same gross notional N, its only parameter.

    Leg quantity = N * w_i / sum(|w|) / close of the leg at decision time, rounded toward
    zero to whole shares, in `Decimal` (closes through the kernel's float -> price
    function, weights as the exact Decimal of their float). Ignores strength. A leg
    without that close, or a leg with a nonzero weight that rounds to zero shares, makes
    the intent unsizable (ADR 0003, Stage 1).
    """

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        check_param_keys(params, {"gross_notional"})
        raw = params["gross_notional"]
        gross_notional = decimal_param(raw, "gross_notional")
        if gross_notional <= 0:
            raise ValueError(f"gross_notional must be positive, got {raw!r}")
        return {"gross_notional": gross_notional}

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        gross_notional = self.normalize_params(params)["gross_notional"]
        assert isinstance(gross_notional, Decimal)  # normalize_params yields a Decimal
        self._gross_notional = gross_notional

    def size(
        self,
        intents: Mapping[IntentKey, OpenIntent | UpdateIntent],
        data_view: DataView,
        portfolio_view: PortfolioView,
        intent_books: Mapping[str, IntentBook],
    ) -> Mapping[IntentKey, Target | RejectedUnsizable]:
        return {key: self._size_one(intent, data_view) for key, intent in intents.items()}

    def _size_one(
        self, intent: OpenIntent | UpdateIntent, data_view: DataView
    ) -> Target | RejectedUnsizable:
        instruments = [leg.instrument for leg in intent.legs]
        closes = data_view.bars(BarField.CLOSE, instruments, lookback=1)
        if closes.shape[0] == 0:
            return RejectedUnsizable("no session in the data view")
        prices: dict[Instrument, Decimal] = {}
        for instrument, close in zip(instruments, closes[-1], strict=True):
            if math.isnan(close):
                return RejectedUnsizable(f"no close for {instrument} at decision time")
            prices[instrument] = price_from_float(float(close))
        gross_weight = sum(abs(Decimal(leg.weight)) for leg in intent.legs)
        quantities = {
            leg.instrument: int(
                (
                    self._gross_notional
                    * Decimal(leg.weight)
                    / gross_weight
                    / prices[leg.instrument]
                ).to_integral_value(rounding=ROUND_DOWN)
            )
            for leg in intent.legs
        }
        for leg in intent.legs:
            if leg.weight != 0 and quantities[leg.instrument] == 0:
                return RejectedUnsizable(f"{leg.instrument} rounds to zero shares")
        return Target(quantities)
