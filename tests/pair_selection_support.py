"""Helpers of the pair selection tests (#318): a synthetic design with three eligible
instruments and one factor, and an independent numpy model of a refit.

The model uses neither windtunnel nor statsmodels: log returns between consecutive sessions
valid for a group (a sector, or all eligible instruments without sectors: a session is valid
for it if every factor of the group and every instrument of the group inside its eligibility
window has a close), a weighted least-squares regression per eligible instrument on a
constant and the group's factors' returns (the common factors, then the sector factor) with
decay weights 0.5^(age / half-life), and per candidate pair of the group its own levels: the
cumulative residual returns between consecutive sessions valid for the pair (both legs and the
group's factors have a close), from 0 at the pair's first valid session of the factor window,
anchored at the group's last valid session of it (#396). Per candidate pair an
Engle-Granger test with its own augmented Dickey-Fuller regression and MacKinnon's (1994)
p-value for N = 2 with constant (coefficients written out; `math.erfc`). Its p-value agrees
with the table of critical values of MacKinnon (2010) (-3.89644, -3.33613, -3.04445 give
0.010032, 0.049956, 0.100014) and with statsmodels' `coint` to 4e-14 over 200 random cases
(scratch script in the PR of #318).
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
class SectorSpec:
    """A sector of the model: its name, its sector factor and its instruments."""

    name: str
    sector_factor: str
    instruments: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ModelParams:
    """The model's parameters; `sectors` empty means no sectors (one group of every eligible
    instrument, regressed on `factors`)."""

    eligible: tuple[str, ...]
    factors: tuple[str, ...]
    factor_lookback: int
    factor_min_observations: int
    half_life: int
    hedge_lookback: int
    hedge_min_observations: int
    lags: int
    sectors: tuple[SectorSpec, ...] = ()


@dataclass(frozen=True, slots=True)
class ModelGroup:
    """A sector, or the one group of a strategy without sectors: its members (in `eligible`
    order) and its sector factor, None without sectors."""

    name: str
    sector_factor: str | None
    members: tuple[str, ...]


def model_groups(params: ModelParams) -> list[ModelGroup]:
    if not params.sectors:
        return [ModelGroup("", None, params.eligible)]
    return [
        ModelGroup(s.name, s.sector_factor, tuple(i for i in params.eligible if i in s.instruments))
        for s in params.sectors
    ]


def group_pairs(group: ModelGroup) -> list[tuple[str, str]]:
    """The candidate pairs of a group: every two members, the earlier one the first leg."""
    return list(combinations(group.members, 2))


def candidate_pairs(params: ModelParams) -> list[tuple[str, str]]:
    """All candidate pairs in eligible-lexicographic order, those within a group."""
    group_of = {i: g.name for g in model_groups(params) for i in g.members}
    return [(a, b) for a, b in combinations(params.eligible, 2) if group_of[a] == group_of[b]]


def factors_of(params: ModelParams, group: ModelGroup) -> tuple[str, ...]:
    """The regressors of a group: the common factors, then its sector factor."""
    return (*params.factors, *(() if group.sector_factor is None else (group.sector_factor,)))


@dataclass(frozen=True, slots=True)
class WindowSpec:
    """Eligibility windows in rows of the closes (#395): per eligible instrument the first
    and the last row of its window, for the instruments that have one."""

    first: Mapping[str, int]
    last: Mapping[str, int]


NO_WINDOWS: Final = WindowSpec({}, {})
_NO_END: Final = 10**9


@dataclass(frozen=True, slots=True)
class ModelRefit:
    """The model's refit of one group (a sector, or all eligible instruments): `participants`
    are its members whose window covers the factor window and has not ended; `constants`,
    `loadings` and `anchor_levels` (the sector mask's cumulative residual returns at the
    anchor row) hold one row per participant, in that order; per candidate pair of the group
    (`pairs`) its test and the frozen mean and sample standard deviation of its spread over
    the hedge window, None unless both legs are participants with a valid level fit, the
    pair's own levels at the anchor row (`pair_anchors`) and its levels in the hedge window
    (`hedge_levels`, one row per session valid for the pair; None as its test is)."""

    pairs: tuple[tuple[str, str], ...]
    tests: tuple[ModelTest | None, ...]
    moments: tuple[tuple[float, float] | None, ...]
    pair_anchors: tuple[tuple[float, float] | None, ...]
    hedge_levels: tuple[NDArray[np.float64] | None, ...]
    constants: NDArray[np.float64]
    loadings: NDArray[np.float64]
    anchor_row: int
    anchor_levels: NDArray[np.float64]
    participants: tuple[str, ...]
    factors: tuple[str, ...]


WindowedRefit = ModelRefit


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


def group_logs(
    closes: Mapping[str, NDArray[np.float64]],
    params: ModelParams,
    windows: WindowSpec,
    group: ModelGroup,
) -> tuple[NDArray[np.float64], NDArray[np.bool_], NDArray[np.bool_]]:
    """The log closes of a group (its members, then its factors), NaN outside a member's
    window; per row and column whether it is inside its window; and the validity of the rows
    for the group (the sector mask): every factor and every member inside its window has a
    close."""
    names = (*group.members, *factors_of(params, group))
    first, last = window_rows(closes, params, windows)
    n = len(closes[names[0]])
    rows = np.arange(n)
    inside = np.ones((n, len(names)), dtype=np.bool_)
    for k, name in enumerate(group.members):
        f = first[params.eligible.index(name)]
        end = last[params.eligible.index(name)]
        inside[:, k] = False if f is None else (rows >= f) & (rows <= end)
    with np.errstate(invalid="ignore", divide="ignore"):
        logs = np.column_stack([np.log(closes[x]) for x in names])
    logs = np.where(inside, logs, np.nan)
    valid = np.all(np.isfinite(logs) | ~inside, axis=1)
    return logs, inside, valid


def windowed_logs(
    closes: Mapping[str, NDArray[np.float64]], params: ModelParams, windows: WindowSpec
) -> tuple[NDArray[np.float64], NDArray[np.bool_], NDArray[np.bool_]]:
    """`group_logs` of the first group (the only one without sectors)."""
    return group_logs(closes, params, windows, model_groups(params)[0])


def windowed_model_refit(
    closes: Mapping[str, NDArray[np.float64]],
    end: int,
    params: ModelParams,
    windows: WindowSpec,
    group: ModelGroup | None = None,
) -> ModelRefit | None:
    """The refit of a group (default: the first) at row `end`, or None if it is not adopted.

    A sector takes part iff its sector factor's first bar is at or before the factor window's
    first row; an instrument iff its first row is at or before it and `end` is at or before
    its last row; a candidate pair is tested iff both legs take part. One factor fit over the
    participants' returns between consecutive rows valid for the group (every factor and every
    member inside its window has a close, also the members that take no part); each pair's
    levels, level fit and test run on the rows valid for the pair (both legs and the group's
    factors have a close), under the group's constants and loadings, anchored at the group's
    anchor row."""
    group = group or model_groups(params)[0]
    first, last = window_rows(closes, params, windows)
    start = max(end + 1 - (params.factor_lookback + 1), 0)
    if group.sector_factor is not None:
        bars = np.flatnonzero(np.isfinite(closes[group.sector_factor]))
        if len(bars) == 0 or bars[0] > start:
            return None
    participants = tuple(
        name
        for name in group.members
        if (f := first[params.eligible.index(name)]) is not None
        and f <= start
        and end <= last[params.eligible.index(name)]
    )
    pairs = group_pairs(group)
    if not any(a in participants and b in participants for a, b in pairs):
        return None
    logs, _, valid = group_logs(closes, params, windows, group)
    factors = factors_of(params, group)
    rows = np.flatnonzero(valid[start : end + 1]) + start
    if len(rows) - 1 < params.factor_min_observations:
        return None
    columns = [group.members.index(x) for x in participants] + [
        len(group.members) + k for k in range(len(factors))
    ]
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
    anchor_row = int(ends[-1])
    tests: list[ModelTest | None] = []
    moments: list[tuple[float, float] | None] = []
    anchors: list[tuple[float, float] | None] = []
    hedge_levels: list[NDArray[np.float64] | None] = []
    for a, b in pairs:
        if a not in participants or b not in participants:
            tests.append(None)
            moments.append(None)
            anchors.append(None)
            hedge_levels.append(None)
            continue
        legs = [group.members.index(a), group.members.index(b)]
        cut = [*legs, *range(len(group.members), logs.shape[1])]
        ok = np.isfinite(logs[start : end + 1][:, cut]).all(axis=1)
        pair_rows = np.flatnonzero(ok) + start
        pair_returns = np.diff(logs[pair_rows][:, cut], axis=0)
        rows_a, rows_b = participants.index(a), participants.index(b)
        residual = (
            pair_returns[:, :2]
            - coefficients[[rows_a, rows_b], 0]
            - (pair_returns[:, 2:] @ coefficients[[rows_a, rows_b], 1:].T)
        )
        levels = np.vstack([np.zeros(2), np.cumsum(residual, axis=0)])
        at_anchor = levels[int(np.flatnonzero(pair_rows == anchor_row)[0])]
        anchors.append((float(at_anchor[0]), float(at_anchor[1])))
        in_hedge = pair_rows >= (end + 1) - params.hedge_lookback
        if in_hedge.sum() < params.hedge_min_observations:
            tests.append(None)
            moments.append(None)
            hedge_levels.append(None)
            continue
        test = engle_granger(levels[in_hedge, 0], levels[in_hedge, 1], params.lags)
        tests.append(test)
        hedge_levels.append(levels[in_hedge])
        spread = levels[in_hedge, 0] - test.hedge_ratio * levels[in_hedge, 1]
        moments.append((float(spread.mean()), float(spread.std(ddof=1))))
    if all(t is None for t in tests):
        return None
    return ModelRefit(
        tuple(pairs),
        tuple(tests),
        tuple(moments),
        tuple(anchors),
        tuple(hedge_levels),
        coefficients[:, 0],
        coefficients[:, 1:],
        anchor_row,
        cumulative[-1],
        participants,
        factors,
    )


def windowed_levels_at(
    closes: Mapping[str, NDArray[np.float64]],
    refit: ModelRefit,
    params: ModelParams,
    windows: WindowSpec,
    row: int,
    group: ModelGroup | None = None,
) -> NDArray[np.float64]:
    """The cumulative residual returns of the refit's participants at the row `row` after the
    anchor, on the rows valid for the group: the anchor's plus the residual returns between
    consecutive valid rows up to `row`; NaN for a participant outside its window at any row
    of those returns."""
    group = group or model_groups(params)[0]
    logs, _, valid = group_logs(closes, params, windows, group)
    columns = [group.members.index(x) for x in refit.participants] + [
        len(group.members) + k for k in range(len(refit.factors))
    ]
    sub = logs[refit.anchor_row : row + 1][:, columns]
    kept = sub[valid[refit.anchor_row : row + 1]]
    returns = np.diff(kept, axis=0)
    count = len(refit.participants)
    residuals = returns[:, :count] - refit.constants - returns[:, count:] @ refit.loadings.T
    return refit.anchor_levels + residuals.sum(axis=0)


def pair_z_score(
    closes: Mapping[str, NDArray[np.float64]],
    refit: ModelRefit,
    params: ModelParams,
    windows: WindowSpec,
    pair: int,
    row: int,
    group: ModelGroup | None = None,
) -> float | None:
    """The z-score of the group's candidate pair `pair` at the session `row` under the refit's
    frozen mean and standard deviation, from the pair's levels on the rows valid for the pair
    (both legs inside their windows and the group's factors have a close), anchored at the
    refit's anchor row with the pair's own levels there; None if `row` is not valid for it."""
    group = group or model_groups(params)[0]
    logs, _, _ = group_logs(closes, params, windows, group)
    a, b = refit.pairs[pair]
    test, moments, anchor = refit.tests[pair], refit.moments[pair], refit.pair_anchors[pair]
    assert test is not None and moments is not None and anchor is not None
    cut = [group.members.index(a), group.members.index(b)]
    cut += list(range(len(group.members), logs.shape[1]))
    ok = np.isfinite(logs[refit.anchor_row : row + 1][:, cut]).all(axis=1)
    if not ok[-1]:
        return None
    kept = logs[refit.anchor_row : row + 1][ok][:, cut]
    returns = np.diff(kept, axis=0)
    i, j = refit.participants.index(a), refit.participants.index(b)
    residual = returns[:, :2] - refit.constants[[i, j]] - returns[:, 2:] @ refit.loadings[[i, j]].T
    levels = np.array(anchor) + residual.sum(axis=0)
    mean, standard_deviation = moments
    return float((levels[0] - test.hedge_ratio * levels[1] - mean) / standard_deviation)


def model_refit(
    closes: Mapping[str, NDArray[np.float64]], end: int, params: ModelParams
) -> ModelRefit | None:
    """The refit at the session with row `end` of the closes (NaN: no bar) without eligibility
    windows, or None if it is not adopted."""
    return windowed_model_refit(closes, end, params, NO_WINDOWS)


def levels_at(
    closes: Mapping[str, NDArray[np.float64]], refit: ModelRefit, params: ModelParams, row: int
) -> NDArray[np.float64]:
    """`windowed_levels_at` without eligibility windows."""
    return windowed_levels_at(closes, refit, params, NO_WINDOWS, row)


def frozen_z_score(
    closes: Mapping[str, NDArray[np.float64]],
    refit: ModelRefit,
    params: ModelParams,
    pair: int,
    row: int,
) -> float:
    """The z-score of candidate pair `pair` at the session `row` under the refit's frozen
    mean and standard deviation, at a session valid for the pair."""
    z = pair_z_score(closes, refit, params, NO_WINDOWS, pair, row)
    assert z is not None
    return z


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


SECTOR_ELIGIBLE: Final = ("QQ", "ZZ", "AA", "BB", "MM", "NN")
SECTOR_SPECS: Final = (
    SectorSpec("tech", "SF1", ("ZZ", "AA", "MM")),
    SectorSpec("energy", "SF2", ("QQ", "BB", "NN")),
)
_SECTOR_LOADINGS: Final = {
    "ZZ": (1.0, 0.5),
    "AA": (0.8, 0.7),
    "MM": (1.2, 0.3),
    "QQ": (0.9, 0.6),
    "BB": (1.1, 0.4),
    "NN": (0.7, 0.8),
}


def sector_design(sessions: tuple[Session, ...], seed: int = 7) -> dict[str, NDArray[np.float64]]:
    """Closes of six eligible instruments in two sectors, the market factor MKT and the sector
    factors SF1 and SF2 (#396), no dividends. The residual levels are those of `design_bars`
    for the sector tech (ZZ, AA, MM; trend T1) and for the sector energy (BB = T2, NN =
    (T2 - AR(0.3)) / 1.2; trend T2); QQ, listed first and in energy, is cointegrated with the
    tech instruments' trend T1 (T1 + AR(0.2)), so a test that ignores the sectors selects
    QQ across them. Each log return is the instrument's loading times the market factor's
    return and its second loading times its sector factor's return, plus the difference of its
    residual level."""
    n = len(sessions)
    rng = np.random.default_rng(seed)
    market = 0.0004 + 0.01 * rng.standard_normal(n - 1)
    sector_returns = {
        "SF1": 0.008 * rng.standard_normal(n - 1),
        "SF2": 0.008 * rng.standard_normal(n - 1),
    }
    t1 = np.r_[0.0, np.cumsum(0.02 * rng.standard_normal(n - 1))]
    t2 = np.r_[0.0, np.cumsum(0.02 * rng.standard_normal(n - 1))]

    def ar1(phi: float) -> NDArray[np.float64]:
        noise = 0.003 * rng.standard_normal(n)
        out = np.empty(n)
        out[0] = noise[0]
        for t in range(1, n):
            out[t] = phi * out[t - 1] + noise[t]
        return out

    level = {
        "ZZ": (t1 - ar1(0.8)) / 0.9,
        "AA": t1,
        "MM": (t1 - ar1(0.3)) / 1.2,
        "BB": t2,
        "NN": (t2 - ar1(0.3)) / 1.2,
        "QQ": t1 + ar1(0.2),
    }
    out: dict[str, NDArray[np.float64]] = {}
    for name in SECTOR_ELIGIBLE:
        sector_factor = "SF1" if name in SECTOR_SPECS[0].instruments else "SF2"
        on_market, on_sector = _SECTOR_LOADINGS[name]
        r = on_market * market + on_sector * sector_returns[sector_factor] + np.diff(level[name])
        out[name] = 100.0 * np.exp(np.r_[0.0, np.cumsum(r)])
    out["MKT"] = 100.0 * np.exp(np.r_[0.0, np.cumsum(market)])
    for name, returns in sector_returns.items():
        out[name] = 50.0 * np.exp(np.r_[0.0, np.cumsum(returns)])
    return out
