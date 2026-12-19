"""Helpers of the pair selection tests (#318): a synthetic design with three eligible
instruments and one factor, and an independent numpy model of a refit.

The model uses neither windtunnel nor statsmodels: log returns between an instrument's own
valid sessions (a session is valid if every eligible instrument and factor has a close), a
weighted least-squares regression per eligible instrument on a constant and the factor's
returns with decay weights 0.5^(age / half-life), the cumulative residual returns from 0 at
the factor window's first valid session, and per candidate pair an Engle-Granger test with its own
augmented Dickey-Fuller regression and MacKinnon's (1994) p-value for N = 2 with constant
(coefficients written out; `math.erfc`). Its p-value agrees with the table of critical values
of MacKinnon (2010) (-3.89644, -3.33613, -3.04445 give 0.010032, 0.049956, 0.100014) and
with statsmodels' `coint` to 4e-14 over 200 random cases (scratch script in the PR of #318).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import combinations
from typing import Final

import numpy as np
from numpy.typing import NDArray

from windtunnel.kernel import Instrument, Session
from windtunnel.snapshot import Bar

_SMALL_P: Final = (2.92, 1.5012, 0.039796)
_LARGE_P: Final = (2.1945, 0.64695, -0.29198, -0.042377)
_TAU_MAX, _TAU_MIN, _TAU_STAR = 0.92, -18.86, -2.62


def mackinnon_p(tau: float) -> float:
    """MacKinnon's (1994) asymptotic p-value, N = 2 with constant."""
    if tau > _TAU_MAX:
        return 1.0
    if tau < _TAU_MIN:
        return 0.0
    coefficients = _SMALL_P if tau <= _TAU_STAR else _LARGE_P
    x = sum(c * tau**i for i, c in enumerate(coefficients))
    return 0.5 * math.erfc(-x / math.sqrt(2))


@dataclass(frozen=True, slots=True)
class ModelTest:
    hedge_ratio: float
    observations: int
    statistic: float
    p_value: float


def engle_granger(first: NDArray[np.float64], second: NDArray[np.float64], lags: int) -> ModelTest:
    """OLS with intercept of `first` on `second`, then the ADF regression without constant on
    the residuals with `lags` lagged differences."""
    design = np.column_stack([np.ones(len(second)), second])
    coefficients, *_ = np.linalg.lstsq(design, first, rcond=None)
    u = first - design @ coefficients
    du = np.diff(u)
    rows = len(du) - lags
    columns = [u[lags:-1]] + [du[lags - j : len(du) - j] for j in range(1, lags + 1)]
    z = np.column_stack(columns)
    y = du[lags:]
    g, *_ = np.linalg.lstsq(z, y, rcond=None)
    e = y - z @ g
    s2 = e @ e / (rows - z.shape[1])
    tau = float(g[0] / math.sqrt((s2 * np.linalg.inv(z.T @ z))[0, 0]))
    return ModelTest(float(coefficients[1]), len(first), tau, mackinnon_p(tau))


@dataclass(frozen=True, slots=True)
class ModelParams:
    eligible: tuple[str, ...]
    factors: tuple[str, ...]
    factor_lookback: int
    factor_min_observations: int
    half_life: int
    hedge_lookback: int
    hedge_min_observations: int
    lags: int


@dataclass(frozen=True, slots=True)
class ModelRefit:
    """The model's refit: per candidate pair (in order) its test or None, the pair's frozen
    mean and sample standard deviation of the spread over the hedge window, the constants
    and loadings of the eligible instruments, and the anchor (the factor window's last valid
    session as a row of the closes, and the cumulative residual returns there)."""

    tests: tuple[ModelTest | None, ...]
    moments: tuple[tuple[float, float] | None, ...]
    constants: NDArray[np.float64]
    loadings: NDArray[np.float64]
    anchor_row: int
    anchor_levels: NDArray[np.float64]


def model_refit(
    closes: Mapping[str, NDArray[np.float64]], end: int, params: ModelParams
) -> ModelRefit | None:
    """The refit at the session with row `end` of the closes (NaN: no bar), or None if the
    factor window holds too few returns."""
    names = (*params.eligible, *params.factors)
    first = max(end + 1 - (params.factor_lookback + 1), 0)
    logs = np.column_stack([np.log(closes[n][first : end + 1]) for n in names])
    valid = np.isfinite(logs).all(axis=1)
    rows = np.flatnonzero(valid)
    returns = np.diff(logs[rows], axis=0)
    ends = rows[1:]
    if len(returns) < params.factor_min_observations:
        return None
    ages = len(logs) - 1 - ends
    weights = 0.5 ** (ages / params.half_life)
    legs = len(params.eligible)
    design = np.column_stack([np.ones(len(returns)), returns[:, legs:]])
    scaled = design * np.sqrt(weights)[:, None]
    residuals = np.empty((len(returns), legs))
    coefficients = np.empty((legs, design.shape[1]))
    for k in range(legs):
        b, *_ = np.linalg.lstsq(scaled, returns[:, k] * np.sqrt(weights), rcond=None)
        coefficients[k] = b
        residuals[:, k] = returns[:, k] - design @ b
    cumulative = np.vstack([np.zeros(legs), np.cumsum(residuals, axis=0)])
    in_hedge = rows >= len(logs) - params.hedge_lookback
    tests: list[ModelTest | None] = []
    moments: list[tuple[float, float] | None] = []
    for i, j in combinations(range(legs), 2):
        if in_hedge.sum() < params.hedge_min_observations:
            tests.append(None)
            moments.append(None)
            continue
        test = engle_granger(cumulative[in_hedge, i], cumulative[in_hedge, j], params.lags)
        tests.append(test)
        spread = cumulative[in_hedge, i] - test.hedge_ratio * cumulative[in_hedge, j]
        moments.append((float(spread.mean()), float(spread.std(ddof=1))))
    return ModelRefit(
        tuple(tests),
        tuple(moments),
        coefficients[:, 0],
        coefficients[:, 1:],
        first + int(ends[-1]),
        cumulative[-1],
    )


def levels_at(
    closes: Mapping[str, NDArray[np.float64]], refit: ModelRefit, params: ModelParams, row: int
) -> NDArray[np.float64]:
    """The cumulative residual returns of the eligible instruments at the session `row` after
    the refit's anchor, under the refit's constants and loadings: the anchor's plus the
    residual returns between consecutive valid sessions up to `row`."""
    names = (*params.eligible, *params.factors)
    logs = np.column_stack([np.log(closes[n][refit.anchor_row : row + 1]) for n in names])
    valid = np.isfinite(logs).all(axis=1)
    returns = np.diff(logs[valid], axis=0)
    legs = len(params.eligible)
    residuals = returns[:, :legs] - refit.constants - returns[:, legs:] @ refit.loadings.T
    return refit.anchor_levels + residuals.sum(axis=0)


def frozen_z_score(
    closes: Mapping[str, NDArray[np.float64]],
    refit: ModelRefit,
    params: ModelParams,
    pair: int,
    row: int,
) -> float:
    """The z-score of candidate pair `pair` at the session `row` under the refit's frozen
    mean and standard deviation."""
    i, j = list(combinations(range(len(params.eligible)), 2))[pair]
    test, moments = refit.tests[pair], refit.moments[pair]
    assert test is not None and moments is not None
    levels = levels_at(closes, refit, params, row)
    mean, standard_deviation = moments
    return float((levels[i] - test.hedge_ratio * levels[j] - mean) / standard_deviation)


@dataclass(frozen=True, slots=True)
class WindowSpec:
    """Eligibility windows in rows of the closes (#395): per eligible instrument the first
    and the last row of its window, for the instruments that have one."""

    first: Mapping[str, int]
    last: Mapping[str, int]


NO_WINDOWS: Final = WindowSpec({}, {})
_NO_END: Final = 10**9


@dataclass(frozen=True, slots=True)
class WindowedRefit(ModelRefit):
    """The refit of the windowed model: `participants` are the eligible instruments (indices
    into `ModelParams.eligible`) whose window covers the factor window and has not ended; the
    `constants`, `loadings` and `anchor_levels` hold one row per participant, in that order,
    and a candidate pair's test is None unless both its legs are participants."""

    participants: tuple[int, ...]


def window_rows(
    closes: Mapping[str, NDArray[np.float64]], params: ModelParams, windows: WindowSpec
) -> tuple[list[int | None], list[int]]:
    """F_i and L_i per eligible instrument as rows: F_i the later of the first row set and
    the first row with a close (None without a bar); L_i the last row set, else no end."""
    first: list[int | None] = []
    last: list[int] = []
    for name in params.eligible:
        bars = np.flatnonzero(np.isfinite(closes[name]))
        first.append(None if len(bars) == 0 else max(windows.first.get(name, 0), int(bars[0])))
        last.append(windows.last.get(name, _NO_END))
    return first, last


def windowed_logs(
    closes: Mapping[str, NDArray[np.float64]], params: ModelParams, windows: WindowSpec
) -> tuple[NDArray[np.float64], NDArray[np.bool_], NDArray[np.bool_]]:
    """The log closes (eligible instruments, then factors), NaN outside an instrument's
    window; per row and column whether it is inside its window; and the validity of the rows:
    every factor and every instrument inside its window has a close."""
    names = (*params.eligible, *params.factors)
    first, last = window_rows(closes, params, windows)
    n = len(closes[names[0]])
    rows = np.arange(n)[:, None]
    inside = np.ones((n, len(names)), dtype=np.bool_)
    for k in range(len(params.eligible)):
        f = first[k]
        inside[:, k] = False if f is None else (rows[:, 0] >= f) & (rows[:, 0] <= last[k])
    with np.errstate(invalid="ignore", divide="ignore"):
        logs = np.column_stack([np.log(closes[x]) for x in names])
    logs = np.where(inside, logs, np.nan)
    valid = np.all(np.isfinite(logs) | ~inside, axis=1)
    return logs, inside, valid


def windowed_model_refit(
    closes: Mapping[str, NDArray[np.float64]],
    end: int,
    params: ModelParams,
    windows: WindowSpec,
) -> WindowedRefit | None:
    """The refit at row `end` under eligibility windows, or None if it is not adopted: an
    instrument takes part iff its first row is at or before the factor window's first row and
    `end` is at or before its last row; a candidate pair is tested iff both legs take part;
    one factor fit over the participants' returns between consecutive valid rows (the mask
    ignores the instruments outside their windows)."""
    first, last = window_rows(closes, params, windows)
    logs, _, valid = windowed_logs(closes, params, windows)
    legs = len(params.eligible)
    start = max(end + 1 - (params.factor_lookback + 1), 0)
    participants = tuple(
        k
        for k in range(legs)
        if first[k] is not None and first[k] <= start and end <= last[k]  # type: ignore[operator]  # not None
    )
    pairs = list(combinations(range(legs), 2))
    if not any(i in participants and j in participants for i, j in pairs):
        return None
    rows = np.flatnonzero(valid[start : end + 1]) + start
    if len(rows) - 1 < params.factor_min_observations:
        return None
    columns = [*participants, *range(legs, logs.shape[1])]
    returns = np.diff(logs[rows][:, columns], axis=0)
    ends = rows[1:]
    ages = (end + 1 - start) - 1 - (ends - start)
    weights = 0.5 ** (ages / params.half_life)
    count = len(participants)
    design = np.column_stack([np.ones(len(returns)), returns[:, count:]])
    scaled = design * np.sqrt(weights)[:, None]
    residuals = np.empty((len(returns), count))
    coefficients = np.empty((count, design.shape[1]))
    for k in range(count):
        b, *_ = np.linalg.lstsq(scaled, returns[:, k] * np.sqrt(weights), rcond=None)
        coefficients[k] = b
        residuals[:, k] = returns[:, k] - design @ b
    cumulative = np.vstack([np.zeros(count), np.cumsum(residuals, axis=0)])
    in_hedge = rows >= (end + 1) - params.hedge_lookback
    tests: list[ModelTest | None] = []
    moments: list[tuple[float, float] | None] = []
    for i, j in pairs:
        if (
            i not in participants
            or j not in participants
            or in_hedge.sum() < (params.hedge_min_observations)
        ):
            tests.append(None)
            moments.append(None)
            continue
        a, b = participants.index(i), participants.index(j)
        test = engle_granger(cumulative[in_hedge, a], cumulative[in_hedge, b], params.lags)
        tests.append(test)
        spread = cumulative[in_hedge, a] - test.hedge_ratio * cumulative[in_hedge, b]
        moments.append((float(spread.mean()), float(spread.std(ddof=1))))
    if all(t is None for t in tests):
        return None
    return WindowedRefit(
        tuple(tests),
        tuple(moments),
        coefficients[:, 0],
        coefficients[:, 1:],
        int(ends[-1]),
        cumulative[-1],
        participants,
    )


def windowed_levels_at(
    closes: Mapping[str, NDArray[np.float64]],
    refit: WindowedRefit,
    params: ModelParams,
    windows: WindowSpec,
    row: int,
) -> NDArray[np.float64]:
    """The cumulative residual returns of the refit's participants at the row `row` after the
    anchor: the anchor's plus the residual returns between consecutive valid rows up to `row`;
    NaN for a participant outside its window at any row of those returns."""
    logs, _, valid = windowed_logs(closes, params, windows)
    legs = len(params.eligible)
    columns = [*refit.participants, *range(legs, logs.shape[1])]
    sub = logs[refit.anchor_row : row + 1][:, columns]
    kept = sub[valid[refit.anchor_row : row + 1]]
    returns = np.diff(kept, axis=0)
    count = len(refit.participants)
    residuals = returns[:, :count] - refit.constants - returns[:, count:] @ refit.loadings.T
    return refit.anchor_levels + residuals.sum(axis=0)


def selected_pairs(
    tests: Sequence[ModelTest | None], max_p_value: float, max_pairs: int
) -> tuple[int, ...]:
    """The up to `max_pairs` pairs with the lowest p-values among those <= `max_p_value`,
    ties by the lower statistic, then by candidate-pair order; in candidate-pair order."""
    passing = sorted(
        (t.p_value, t.statistic, k)
        for k, t in enumerate(tests)
        if t is not None and t.p_value <= max_p_value
    )
    return tuple(sorted(k for _, _, k in passing[:max_pairs]))


def design_bars(
    sessions: tuple[Session, ...],
    eligible: tuple[str, str, str],
    factor: str,
    *,
    seed: int,
    independent_from: int | None = None,
) -> dict[str, NDArray[np.float64]]:
    """Closes of three eligible instruments and one factor, no dividends.

    The residual levels share one random-walk trend: the second instrument's is the trend
    X, the first's (X - s1) / 0.9 with s1 an AR(1) with coefficient 0.8, the third's
    (X - s2) / 1.2 with s2 an AR(1) with coefficient 0.3, so every candidate pair is
    cointegrated, the pair of the second and third most strongly. From the session row
    `independent_from` on, each level is an independent random walk instead. Each log return
    is 1, 0.8, 1.2 times the factor's return plus the difference of its residual level."""
    n = len(sessions)
    rng = np.random.default_rng(seed)
    factor_returns = 0.0004 + 0.01 * rng.standard_normal(n - 1)
    trend = np.r_[0.0, np.cumsum(0.02 * rng.standard_normal(n - 1))]

    def ar1(phi: float) -> NDArray[np.float64]:
        noise = 0.003 * rng.standard_normal(n)
        out = np.empty(n)
        out[0] = noise[0]
        for t in range(1, n):
            out[t] = phi * out[t - 1] + noise[t]
        return out

    levels = np.column_stack([(trend - ar1(0.8)) / 0.9, trend, (trend - ar1(0.3)) / 1.2])
    if independent_from is not None:
        walks = np.cumsum(0.02 * rng.standard_normal((n, 3)), axis=0)
        levels[independent_from:] = levels[independent_from - 1] + (
            walks[independent_from:] - walks[independent_from - 1]
        )
    loadings = (1.0, 0.8, 1.2)
    out: dict[str, NDArray[np.float64]] = {}
    for k, name in enumerate(eligible):
        returns = loadings[k] * factor_returns + np.diff(levels[:, k])
        out[name] = 100.0 * np.exp(np.r_[0.0, np.cumsum(returns)])
    out[factor] = 100.0 * np.exp(np.r_[0.0, np.cumsum(factor_returns)])
    return out


def bars_of(
    sessions: tuple[Session, ...], closes: Mapping[str, NDArray[np.float64]]
) -> tuple[Bar, ...]:
    """One bar per session and instrument with a finite close; open, high, low and close
    equal."""
    return tuple(
        Bar(Instrument(name), session, price, price, price, price, 1000.0)
        for name, series in closes.items()
        for session, price in zip(sessions, series.tolist(), strict=True)
        if math.isfinite(price)
    )
