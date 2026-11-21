"""FixedBpsSlippage, Stage 1's slippage (ADR 0004, Costs)."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from typing import Final

from windtunnel.kernel import PRICE_QUANTUM, ParamValue

_BPS_PER_UNIT: Final = Decimal(10_000)


class FixedBpsSlippage:
    """Implements `Slippage`: a fixed number of basis points, always against the trade.

    A buy fills at reference price * (1 + bps / 10^4), a sell at reference price *
    (1 - bps / 10^4), quantized to scale 6 with ROUND_HALF_EVEN. `bps` is a required
    `Decimal` (a str in TOML) with 0 <= bps < 10^4.
    """

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        if set(params) != {"bps"}:
            raise ValueError(f"FixedBpsSlippage takes exactly 'bps', got {sorted(params)}")
        raw = params["bps"]
        if isinstance(raw, Decimal):
            bps = raw
        elif isinstance(raw, str):
            try:
                bps = Decimal(raw)
            except InvalidOperation:
                raise ValueError(f"bps is not a decimal number: {raw!r}") from None
        else:
            raise ValueError(f"bps must be a Decimal written as a str, got {raw!r}")
        if not bps.is_finite() or not 0 <= bps < _BPS_PER_UNIT:
            raise ValueError(f"bps must be finite with 0 <= bps < 10000, got {raw!r}")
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
