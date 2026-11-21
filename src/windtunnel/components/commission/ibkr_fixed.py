"""IbkrFixed, Stage 1's commission (ADR 0004, Costs): US stocks, IBKR Pro Fixed."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from decimal import ROUND_HALF_EVEN, Decimal, Inexact, InvalidOperation, localcontext
from typing import Final

from windtunnel.kernel import CASH_QUANTUM, CostKind, Fill, ParamValue

_PARAMS: Final = (
    "per_share",
    "min_per_order",
    "max_pct_of_trade_value",
    "sec_fee_rate_on_sale_value",
    "taf_rate_per_share_sold",
    "taf_max_per_trade",
    "cat_rate_per_share",
)


def _decimal_params(params: Mapping[str, ParamValue]) -> dict[str, Decimal]:
    if set(params) != set(_PARAMS):
        raise ValueError(f"IbkrFixed takes exactly {sorted(_PARAMS)}, got {sorted(params)}")
    values: dict[str, Decimal] = {}
    for name in _PARAMS:
        raw = params[name]
        if isinstance(raw, Decimal):
            value = raw
        elif isinstance(raw, str):
            try:
                value = Decimal(raw)
            except InvalidOperation:
                raise ValueError(f"{name} is not a decimal number: {raw!r}") from None
        else:
            raise ValueError(f"{name} must be a Decimal written as a str, got {raw!r}")
        if not value.is_finite() or value < 0:
            raise ValueError(f"{name} must be finite and >= 0, got {raw!r}")
        values[name] = value
    return values


@contextmanager
def _exact() -> Iterator[None]:
    # The formulas are products of finite decimals: exact, or the run fails; nothing is
    # rounded before each line is rounded to the cent (decision 3 on #57).
    with localcontext() as context:
        context.traps[Inexact] = True
        yield


def _cent(amount: Decimal) -> Decimal:
    return amount.quantize(CASH_QUANTUM, rounding=ROUND_HALF_EVEN)


class IbkrFixed:
    """Implements `Commission`: brokerage plus the regulatory fees passed through.

    With q the fill quantity and v = |q| * fill price (after slippage, exact):
    brokerage `min(max(per_share * |q|, min_per_order), max_pct_of_trade_value * v)`,
    so the cap wins over the minimum; SEC fee `sec_fee_rate_on_sale_value * v` and FINRA
    TAF `min(taf_rate_per_share_sold * |q|, taf_max_per_trade)` on sells only; CAT fee
    `cat_rate_per_share * |q|` on buys and sells. Each line is rounded to the cent with
    ROUND_HALF_EVEN. Every parameter is a required `Decimal` (a str in TOML) >= 0.
    """

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        return _decimal_params(params)

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        values = _decimal_params(params)
        self._per_share = values["per_share"]
        self._min_per_order = values["min_per_order"]
        self._max_pct_of_trade_value = values["max_pct_of_trade_value"]
        self._sec_fee_rate = values["sec_fee_rate_on_sale_value"]
        self._taf_rate = values["taf_rate_per_share_sold"]
        self._taf_max = values["taf_max_per_trade"]
        self._cat_rate = values["cat_rate_per_share"]

    def commission_lines(self, fill: Fill) -> Mapping[CostKind, Decimal]:
        shares = Decimal(abs(fill.quantity))
        sell = fill.quantity < 0
        zero = Decimal(0)
        with _exact():
            value = shares * fill.fill_price
            brokerage = min(
                max(self._per_share * shares, self._min_per_order),
                self._max_pct_of_trade_value * value,
            )
            sec_fee = self._sec_fee_rate * value if sell else zero
            finra_taf = min(self._taf_rate * shares, self._taf_max) if sell else zero
            cat_fee = self._cat_rate * shares
        return {
            CostKind.BROKERAGE: _cent(brokerage),
            CostKind.SEC_FEE: _cent(sec_fee),
            CostKind.FINRA_TAF: _cent(finra_taf),
            CostKind.CAT_FEE: _cent(cat_fee),
        }
