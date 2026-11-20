"""Cost component configs for run configs in tests (#57; ADR 0004, Costs).

Every parameter is required; the helpers start from zero and change only what a test
names, so a test states the costs it relies on.
"""

from __future__ import annotations

from typing import Final

from windtunnel.kernel import ComponentConfig

IBKR_FIXED: Final = "windtunnel.components.commission.ibkr_fixed:IbkrFixed"
FLAT_BORROW: Final = "windtunnel.components.borrow.flat_borrow:FlatBorrow"
FIXED_BPS_SLIPPAGE: Final = "windtunnel.components.slippage.fixed_bps:FixedBpsSlippage"

_ZERO_COMMISSION: Final = {
    "per_share": "0",
    "min_per_order": "0",
    "max_pct_of_trade_value": "0",
    "sec_fee_rate_on_sale_value": "0",
    "taf_rate_per_share_sold": "0",
    "taf_max_per_trade": "0",
    "cat_rate_per_share": "0",
}


def commission(**params: str) -> ComponentConfig:
    """IbkrFixed with every parameter 0 except `params`."""
    unknown = set(params) - set(_ZERO_COMMISSION)
    if unknown:
        raise ValueError(f"unknown IbkrFixed parameters {sorted(unknown)}")
    return ComponentConfig(IBKR_FIXED, _ZERO_COMMISSION | params)


def borrow(borrow_rate_annual: str = "0", day_count: str = "ACT/360") -> ComponentConfig:
    """FlatBorrow; rate 0 unless given."""
    return ComponentConfig(
        FLAT_BORROW, {"borrow_rate_annual": borrow_rate_annual, "day_count": day_count}
    )


def slippage(bps: str = "0") -> ComponentConfig:
    """FixedBpsSlippage; 0 bps unless given."""
    return ComponentConfig(FIXED_BPS_SLIPPAGE, {"bps": bps})


ZERO_COMMISSION: Final = commission()
ZERO_BORROW: Final = borrow()
ZERO_SLIPPAGE: Final = slippage()
