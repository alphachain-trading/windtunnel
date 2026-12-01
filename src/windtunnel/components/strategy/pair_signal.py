"""The pair signal of the strategy library (#194), plain library code a strategy calls
(ADR 0005); not a component path. Shared by the pair strategies, each of which supplies
its own levels, one series per leg.

The level fit estimates the hedge ratio β by OLS with intercept of the first leg's level
on the second's, and the mean and sample standard deviation of the spread
s = level₁ - β · level₂ over the valid sessions of a window (D1 on #18; D2, D8 on #161).
The z-score of a session is (s - mean) / standard deviation under a fitted state.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray


@dataclass(frozen=True, slots=True)
class LevelFit:
    """A valid level fit: the hedge ratio and the spread's mean and sample standard
    deviation (D6 on #161)."""

    hedge_ratio: float
    mean: float
    standard_deviation: float


def fit_levels(
    levels: NDArray[np.float64], valid: NDArray[np.bool_], min_observations: int
) -> LevelFit | None:
    """The level fit of a window, or None if the fit is invalid (D2, D8 on #161).

    `levels` holds one row per session and one column per leg (first, second), `valid`
    the sessions to use. Pure: OLS, mean and standard deviation use only the valid
    sessions (pairwise deletion). Invalid with fewer than `min_observations` of them, if
    a leg's valid levels are all equal (detected on the inputs, since the mean of equal
    floats need not equal them) or if the spread's standard deviation is 0.
    """
    rows = levels[valid]
    if len(rows) < min_observations:
        return None
    first, second = rows[:, 0], rows[:, 1]
    if np.ptp(first) == 0:
        return None
    if np.ptp(second) == 0:
        return None
    dx = second - second.mean()
    hedge_ratio = float(dx @ (first - first.mean()) / (dx @ dx))
    spread = first - hedge_ratio * second
    standard_deviation = float(spread.std(ddof=1))
    if standard_deviation == 0:
        return None
    return LevelFit(hedge_ratio, float(spread.mean()), standard_deviation)


def z_score(fit: LevelFit, levels: NDArray[np.float64]) -> float:
    """The z-score of the spread of one session's levels (first, second) under `fit`."""
    spread = levels[0] - fit.hedge_ratio * levels[1]
    return float((spread - fit.mean) / fit.standard_deviation)
