"""A synthetic pair with a known hedge ratio, from seeded numpy (test helpers, #163).

log close of A starts at ln 100 and each step adds the drift plus Gaussian noise. The
spread s is an Ornstein-Uhlenbeck process sampled as an AR(1),
s_t = φ · s_{t-1} + η_t, with s_0 from its stationary distribution. log close of
B = (log close of A - alpha - s) / β, so β is the hedge ratio of the pair (A, B) and the spread
sits in the regressor B. The drift and the spread's parameters separate the faulty
estimators of #163; they do not resemble market data.

The draw order (steps of A, then s_0, then η) is that of the derivation script on #163, so a
seed gives the paths the tolerance there was derived for.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Final

import numpy as np

from windtunnel.kernel import Instrument, Session
from windtunnel.snapshot import Bar

HEDGE_RATIO: Final = 1.5
_ALPHA: Final = -1.0
_FIRST_LOG_CLOSE: Final = np.log(100)
_DRIFT: Final = 0.002
_STEP_SD: Final = 0.005
_HALF_LIFE: Final = 2
_PHI: Final = 0.5 ** (1 / _HALF_LIFE)
_INNOVATION_SD: Final = 0.005


def weekdays(monday: date, count: int) -> tuple[Session, ...]:
    """`count` sessions, every weekday from `monday` on, without holidays."""
    assert monday.weekday() == 0
    return tuple(
        Session(monday + timedelta(weeks=week, days=weekday))
        for week, weekday in (divmod(i, 5) for i in range(count))
    )


def synthetic_pair_bars(
    sessions: tuple[Session, ...], first: Instrument, second: Instrument, *, seed: int
) -> tuple[Bar, ...]:
    """One bar per session and leg, `first` being A and `second` being B; open, high, low
    and close are equal and the volume is constant."""
    count = len(sessions)
    rng = np.random.default_rng(seed)
    steps = _DRIFT + _STEP_SD * rng.standard_normal(count - 1)
    log_first = _FIRST_LOG_CLOSE + np.cumsum(np.r_[0, steps])
    spread = np.empty(count)
    spread[0] = _INNOVATION_SD / np.sqrt(1 - _PHI**2) * rng.standard_normal()
    # One innovation per session; the first stays unused, as in the derivation script.
    innovations = _INNOVATION_SD * rng.standard_normal(count)
    for t in range(1, count):
        spread[t] = _PHI * spread[t - 1] + innovations[t]
    log_second = (log_first - _ALPHA - spread) / HEDGE_RATIO
    return tuple(
        Bar(instrument, session, price, price, price, price, 1000.0)
        for instrument, logs in ((first, log_first), (second, log_second))
        for session, price in zip(sessions, np.exp(logs).tolist(), strict=True)
    )
