"""A synthetic pair with a known factor structure and a known hedge ratio of its residual
spread, from seeded numpy (test helpers, #196).

Two factors: a market factor and a sector factor correlated with it, both with nonzero
means. Each leg's log return is its constant plus its loadings times the factor returns
plus its residual return. The residual levels are built as in `synthetic_pair`: the first
leg's is a random walk, the second's is (first - alpha - s) / β with an Ornstein-Uhlenbeck
spread s sampled as an AR(1), so β is the hedge ratio of the residual spread and the
spread sits in the regressor. The residual level carries much more variance than the
spread, because a refit's per-leg constant removes a drift. Only differences of the
residual levels enter the returns, so alpha has no effect on the bars beyond float
rounding; it is kept as the issue states it.

The loadings (D1 on #196) and the constants separate the faulty estimators of #196; they
do not resemble market data.

The draw order (market noise, sector noise, steps of the first residual level, s_0, then
the spread's innovations) is that of the derivation script in the PR of #196, so a seed
gives the paths the tolerance was derived for.
"""

from __future__ import annotations

from typing import Final

import numpy as np

from windtunnel.kernel import Instrument, Session
from windtunnel.snapshot import Bar

HEDGE_RATIO: Final = 1.5
_ALPHA: Final = -1.0
_FIRST_CLOSE: Final = 100.0
_MARKET_MEAN: Final = 0.0004
_MARKET_SD: Final = 0.010
_SECTOR_ON_MARKET: Final = 0.8
_SECTOR_MEAN: Final = 0.0002
_SECTOR_SD: Final = 0.006
# Per leg: the constant and the loadings on (market, sector).
_CONSTANTS: Final = (0.0003, -0.0002)
_LOADINGS: Final = ((2.0, -0.5), (-0.3, 1.5))
_STEP_SD: Final = 0.02
_HALF_LIFE: Final = 2
_PHI: Final = 0.5 ** (1 / _HALF_LIFE)
_INNOVATION_SD: Final = 0.003


def synthetic_factor_pair_bars(
    sessions: tuple[Session, ...],
    first: Instrument,
    second: Instrument,
    market: Instrument,
    sector: Instrument,
    *,
    seed: int,
) -> tuple[Bar, ...]:
    """One bar per session and instrument: the two legs and the two factors. Open, high,
    low and close are equal and the volume is constant."""
    count = len(sessions)
    rng = np.random.default_rng(seed)
    market_returns = _MARKET_MEAN + _MARKET_SD * rng.standard_normal(count - 1)
    sector_returns = (
        _SECTOR_ON_MARKET * market_returns
        + _SECTOR_MEAN
        + _SECTOR_SD * rng.standard_normal(count - 1)
    )
    first_level = np.r_[0, np.cumsum(_STEP_SD * rng.standard_normal(count - 1))]
    spread = np.empty(count)
    spread[0] = _INNOVATION_SD / np.sqrt(1 - _PHI**2) * rng.standard_normal()
    # One innovation per session; the first stays unused, as in the derivation script.
    innovations = _INNOVATION_SD * rng.standard_normal(count)
    for t in range(1, count):
        spread[t] = _PHI * spread[t - 1] + innovations[t]
    second_level = (first_level - _ALPHA - spread) / HEDGE_RATIO
    leg_returns = [
        constant + on_market * market_returns + on_sector * sector_returns + np.diff(level)
        for constant, (on_market, on_sector), level in zip(
            _CONSTANTS, _LOADINGS, (first_level, second_level), strict=True
        )
    ]
    return tuple(
        Bar(instrument, session, price, price, price, price, 1000.0)
        for instrument, returns in zip(
            (first, second, market, sector),
            (*leg_returns, market_returns, sector_returns),
            strict=True,
        )
        for session, price in zip(
            sessions,
            (_FIRST_CLOSE * np.exp(np.r_[0, np.cumsum(returns)])).tolist(),
            strict=True,
        )
    )
