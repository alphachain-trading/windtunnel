"""IbkrFixed, a commission for US stocks, IBKR Pro Fixed (ADR 0004, Costs)."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from fractions import Fraction
from typing import Final

from windtunnel.kernel import (
    CASH_QUANTUM,
    CostKind,
    ParamValue,
    check_param_keys,
    decimal_param,
)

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
    check_param_keys(params, frozenset(_PARAMS))
    values: dict[str, Decimal] = {}
    for name in _PARAMS:
        raw = params[name]
        value = decimal_param(raw, name)
        if value < 0:
            raise ValueError(f"{name} must be >= 0, got {raw!r}")
        values[name] = value
    return values


def _cent(amount: Fraction) -> Decimal:
    # The formulas are exact in `Fraction`; nothing is rounded before each line is rounded
    # to the cent (decision 3 on #57). `round` on a Fraction rounds half to even.
    return round(amount * 100) * CASH_QUANTUM


class IbkrFixed:
    """Implements `Commission`: brokerage plus the regulatory fees passed through.

    With q the fill quantity and v = |q| * fill price (after slippage, exact), in the
    units the caller passes (ADR 0001, Point-in-time units):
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
        self._per_share = Fraction(values["per_share"])
        self._min_per_order = Fraction(values["min_per_order"])
        self._max_pct_of_trade_value = Fraction(values["max_pct_of_trade_value"])
        self._sec_fee_rate = Fraction(values["sec_fee_rate_on_sale_value"])
        self._taf_rate = Fraction(values["taf_rate_per_share_sold"])
        self._taf_max = Fraction(values["taf_max_per_trade"])
        self._cat_rate = Fraction(values["cat_rate_per_share"])

    def commission_lines(
        self, quantity: Fraction, fill_price: Fraction
    ) -> Mapping[CostKind, Decimal]:
        if quantity == 0:
            raise ValueError("a fill quantity is never zero")
        shares = abs(quantity)
        sell = quantity < 0
        zero = Fraction(0)
        value = shares * fill_price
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
