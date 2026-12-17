"""FixedBpsSlippage, a slippage of a fixed number of basis points (ADR 0004, Costs)."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Final

from windtunnel.kernel import PRICE_QUANTUM, ParamValue, check_param_keys, decimal_param

_BPS_PER_UNIT: Final = Decimal(10_000)


class FixedBpsSlippage:
    """Implements `Slippage`: a fixed number of basis points, always against the trade.

    A buy fills at reference price * (1 + bps / 10^4), a sell at reference price *
    (1 - bps / 10^4), quantized to scale 6 with ROUND_HALF_EVEN. `bps` is a required
    `Decimal` (a str in TOML) with 0 <= bps < 10^4.
    """

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        check_param_keys(params, {"bps"})
        raw = params["bps"]
        bps = decimal_param(raw, "bps")
        if not 0 <= bps < _BPS_PER_UNIT:
            raise ValueError(f"bps must satisfy 0 <= bps < 10000, got {raw!r}")
        return {"bps": bps}

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        bps = self.normalize_params(params)["bps"]
        assert isinstance(bps, Decimal)  # normalize_params yields a Decimal
        self._fraction = bps / _BPS_PER_UNIT

    def fill_price(self, quantity: int, reference_price: Decimal) -> Decimal:
        if quantity == 0:
            raise ValueError("an order quantity is never zero")
        factor = 1 + self._fraction if quantity > 0 else 1 - self._fraction
        return (reference_price * factor).quantize(PRICE_QUANTUM, rounding=ROUND_HALF_EVEN)
