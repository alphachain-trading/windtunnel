"""The Scripted strategy declaring the price basis `raw`, for the price basis precondition."""

from __future__ import annotations

from tests.components.scripted_strategy import ScriptedStrategy
from windtunnel.strategy_interface import PriceBasis


class RawScriptedStrategy(ScriptedStrategy):
    @property
    def price_basis(self) -> PriceBasis:
        return PriceBasis.RAW
