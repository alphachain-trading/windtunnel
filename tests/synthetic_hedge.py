"""Synthetic levels with a known hedge ratio, one design per estimator and series of the
`hedge` group (test helpers, #413).

Each design is built so that its own estimator recovers β: in population for the two PCA
designs and for OLS on returns, and with an error that falls with the window for OLS on
levels (Engle and Granger 1987: the levels regression is superconsistent). The levels are
log closes, one column per leg, A first, from seeded numpy.

- `"ols"` on `"levels"`: A is a random walk, the spread s an AR(1) and B = (A - alpha - s) / β, as
  in `tests.synthetic_pair`. B's returns contain the spread's changes, so OLS on returns is
  biased towards 0.
- `"ols"` on `"returns"`: B's returns are iid, A's are c + β times B's plus an iid error; the
  error is in A only, so PCA on returns is biased away from β.
- `"pca"` on `"levels"`: a common random walk f, A = a + β f + u₁, B = b + f + u₂, with iid
  u₁, u₂ of equal variance. The covariance of the levels is var(f) (β, 1)(β, 1)' + σ² I, so
  its first principal component is (β, 1); OLS on levels is attenuated by the error in B.
- `"pca"` on `"returns"`: the same on returns, with an iid common term g.
"""

from __future__ import annotations

from typing import Final

import numpy as np
from numpy.typing import NDArray

from windtunnel.components.strategy.features import FitOn, HedgeKind
from windtunnel.kernel import Instrument, Session
from windtunnel.snapshot import Bar

HEDGE_RATIO: Final = 1.5
type Design = tuple[HedgeKind, FitOn]
DESIGNS: Final[tuple[Design, ...]] = tuple((kind, fit_on) for kind in HedgeKind for fit_on in FitOn)

_LOG_A: Final = np.log(100.0)
_LOG_B: Final = np.log(50.0)
_STEP_SD: Final = 0.01
_ALPHA: Final = -1.0
_HALF_LIFE: Final = 2
_PHI: Final = 0.5 ** (1 / _HALF_LIFE)
_SPREAD_INNOVATION_SD: Final = 0.005
_RETURN_ERROR_SD: Final = 0.01
_LEVEL_ERROR_SD: Final = 0.03
_COMMON_STEP_SD: Final = 0.02
_COMMON_ERROR_SD: Final = 0.01


def design_levels(design: Design, count: int, seed: int) -> NDArray[np.float64]:
    """`count` sessions of both legs' log closes (rows; columns A, B) of `design`."""
    rng = np.random.default_rng(seed)
    match design:
        case (HedgeKind.OLS, FitOn.LEVELS):
            first = _LOG_A + np.cumsum(np.r_[0.0, _STEP_SD * rng.standard_normal(count - 1)])
            spread = np.empty(count)
            spread[0] = _SPREAD_INNOVATION_SD / np.sqrt(1 - _PHI**2) * rng.standard_normal()
            innovations = _SPREAD_INNOVATION_SD * rng.standard_normal(count)
            for t in range(1, count):
                spread[t] = _PHI * spread[t - 1] + innovations[t]
            second = (first - _ALPHA - spread) / HEDGE_RATIO
        case (HedgeKind.OLS, FitOn.RETURNS):
            second_returns = 0.0003 + _STEP_SD * rng.standard_normal(count - 1)
            error = _RETURN_ERROR_SD * rng.standard_normal(count - 1)
            first_returns = 0.0001 + HEDGE_RATIO * second_returns + error
            first = _LOG_A + np.cumsum(np.r_[0.0, first_returns])
            second = _LOG_B + np.cumsum(np.r_[0.0, second_returns])
        case (HedgeKind.PCA, FitOn.LEVELS):
            common = np.cumsum(np.r_[0.0, _COMMON_STEP_SD * rng.standard_normal(count - 1)])
            errors = _LEVEL_ERROR_SD * rng.standard_normal((count, 2))
            first = _LOG_A + HEDGE_RATIO * common + errors[:, 0]
            second = _LOG_B + common + errors[:, 1]
        case (HedgeKind.PCA, FitOn.RETURNS):
            common = _STEP_SD * rng.standard_normal(count - 1)
            errors = _COMMON_ERROR_SD * rng.standard_normal((count - 1, 2))
            first = _LOG_A + np.cumsum(np.r_[0.0, HEDGE_RATIO * common + errors[:, 0]])
            second = _LOG_B + np.cumsum(np.r_[0.0, common + errors[:, 1]])
        case _:
            raise AssertionError(design)
    return np.column_stack([first, second])


def design_bars(
    sessions: tuple[Session, ...],
    first: Instrument,
    second: Instrument,
    levels: NDArray[np.float64],
) -> tuple[Bar, ...]:
    """One bar per session and leg with the close exp(level); open, high, low and close are
    equal and the volume is constant."""
    return tuple(
        Bar(instrument, session, price, price, price, price, 1000.0)
        for instrument, column in ((first, 0), (second, 1))
        for session, price in zip(sessions, np.exp(levels[:, column]).tolist(), strict=True)
    )
