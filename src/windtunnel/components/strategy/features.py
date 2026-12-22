"""The feature functions of the strategy library (glossary: Feature; ADR 0010; #296), plain
library code a strategy calls (ADR 0005); not a component path.

A feature function is pure and deterministic: its value depends only on its arguments. The
strategies compose them explicitly in `refit` and `decide`.

The total-return index (glossary: Total return; D3 on #19; #192) is one of them.

The level fit estimates the hedge ratio β of a window and the mean and sample standard
deviation of the spread s = level₁ - β · level₂ over its valid sessions (D1 on #18; D2, D8
on #161). β comes from one of four estimators (#413): OLS with intercept of the first leg on
the second, or the first principal component of both legs, each fitted on the levels or on
their returns (glossary: Level). The spread and its moments are in levels in all four.
The moments of a z-score are those of the spread at the valid sessions of a window:
`"rolling"` mean and sample standard deviation (ddof 1); `"ewm"` the weighted mean and the
weighted variance with the reliability-weight correction V1² / (V1² - V2) and weights
0.5^(age / `half_life`), age in calendar sessions to the window's last session (D12, D13 on
#212).

The Engle-Granger test (#318; Engle and Granger 1987) tests the spread of the level fit for
a unit root: the augmented Dickey-Fuller statistic of the demeaned spread, without constant
and with a fixed number of lags, and its p-value from MacKinnon's (1994) response surface
for two variables and a constant. Both come from statsmodels' building blocks (`adfuller`,
`mackinnonp`), the algorithm of its `coint`. Its level fit is windtunnel's own OLS fit on
levels, so the tested spread is the traded one only under that hedge (`"ols"` on
`"levels"`); under another, the test still runs on its own OLS level fit.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, fields
from enum import StrEnum
from typing import NewType, assert_never

import numpy as np
from numpy.typing import NDArray
from statsmodels.tsa.adfvalues import mackinnonp  # type: ignore[import-untyped]  # statsmodels ships no type information
from statsmodels.tsa.stattools import adfuller  # type: ignore[import-untyped]  # statsmodels ships no type information

from windtunnel.kernel import Instrument, Session
from windtunnel.strategy_interface import BarField, DataView

FitId = NewType("FitId", str)


@dataclass(frozen=True, slots=True)
class Fit[P]:
    """A fit (glossary: Fit): the parameters estimated at one refit under one fit name,
    constant for its whole life. The fit name is the name of its parameter group, the
    refit session the session of the refit that adopted it."""

    fit_name: str
    refit_session: Session
    parameters: P

    @property
    def fit_id(self) -> FitId:
        """The fit ID (glossary: Fit ID): the fit name and the refit session, e.g.
        `factor_model-2026-03-31`; derived, never stored (ADR 0010)."""
        return FitId(f"{self.fit_name}-{self.refit_session.isoformat()}")


def total_return_index(view: DataView, instruments: Sequence[Instrument]) -> NDArray[np.float64]:
    """The total-return index of `instruments` (columns) over all sessions of the data
    view (rows), NaN where a session is invalid, i.e. the instrument has no close > 0.

    At the first valid session the index equals the close. For consecutive valid sessions
    p < t, index_t / index_p = (close_t + D) / close_p, where D is the cash per share of
    the instrument's dividends with ex-session in (p, t]: a dividend whose ex-session is
    invalid is credited at the next valid session, and one with ex-session at or before
    the first valid session is not credited.

    The index is computed as the close times a factor that changes only at sessions that
    credit a dividend (D1 on #192), so it equals the close exactly before the first
    credited dividend. It runs forward from the first valid session, so a session has the
    same value in every data view that contains it.
    """
    closes = view.bars(BarField.CLOSE, instruments)
    rows = {session: row for row, session in enumerate(view.sessions)}
    dividends = view.dividends()
    index = np.full(closes.shape, np.nan)
    for column, instrument in enumerate(instruments):
        valid = np.flatnonzero(closes[:, column] > 0)
        close = closes[valid, column]
        cash = np.zeros(len(valid))
        for event in dividends:
            if event.instrument != instrument:
                continue
            # The first valid session at or after the ex-session.
            k = int(np.searchsorted(valid, rows[event.ex_session]))
            if 0 < k < len(valid):
                cash[k] += event.cash_per_share
        # Without a dividend the ratio is exactly 1.0, so the factor does not drift.
        index[valid, column] = close * np.cumprod((close + cash) / close)
    return index


def valid_sessions(index: NDArray[np.float64], in_window: NDArray[np.bool_]) -> NDArray[np.bool_]:
    """The validity mask of the rows of a total-return index: a session is valid if every
    column (leg and factor) inside its eligibility window there has a close > 0 (D2 on #161;
    D11 on #19; #395).

    `in_window` has the shape of `index` and tells where a column is inside its window (glossary:
    Eligibility window; always True for a factor). The index is NaN where an instrument has no
    close, which compares as False, and with dividends >= 0 positive where it has one. A cell
    outside its window does not void the session. Run refuses closes <= 0 before the first step
    (ADR 0002); the mask stays, because it also masks missing closes."""
    return np.asarray(((index > 0) | ~in_window).all(axis=1), dtype=np.bool_)


def log_total_return_index(
    index: NDArray[np.float64],
) -> tuple[NDArray[np.float64], NDArray[np.bool_]]:
    """The log of a total-return index, rows as given, NaN where a session is invalid, and
    the validity mask (`valid_sessions`, every column inside its window).

    The log is taken only where valid, so a missing close raises no RuntimeWarning."""
    valid = valid_sessions(index, np.ones(index.shape, dtype=np.bool_))
    logs = np.full(index.shape, np.nan)
    np.log(index, out=logs, where=valid[:, None])
    return logs, valid


def log_returns(
    index: NDArray[np.float64], valid: NDArray[np.bool_]
) -> tuple[NDArray[np.float64], NDArray[np.intp]]:
    """The log returns log(index_t / index_p) between consecutive valid sessions p < t
    (D1 on #195), one row per return and one column per instrument, and the row of `index`
    each return ends at.

    `index` holds one row per session, `valid` the sessions to use. Over invalid sessions
    there is one multi-session return, one observation (D11 on #19). The log is taken only
    of valid rows, so an invalid row raises no RuntimeWarning.
    """
    rows = np.flatnonzero(valid)
    return np.log(index[rows[1:]] / index[rows[:-1]]), rows[1:]


def decay_weights(ages: NDArray[np.intp], half_life: int) -> NDArray[np.float64]:
    """The decay weights 0.5^(age / `half_life`) of these ages in calendar sessions, from an
    observation's session to the caller's reference session: for the factor-model fit a
    return's end session to the refit session (D4, D11 on #19), for the EWM moments a
    spread value's session to the window's last session (#291). The rule `half_life` >= 1
    is checked where the parameter is parsed."""
    weights: NDArray[np.float64] = 0.5 ** (ages / half_life)
    return weights


def equal_weights(n: int) -> NDArray[np.float64]:
    """The weight 1 for each of n returns (ordinary least squares)."""
    return np.ones(n)


@dataclass(frozen=True, slots=True, eq=False)
class FactorModelFit:
    """A valid fit of the factor model to the returns of k instruments on m factors over n
    returns, oldest first, and its diagnostics, computed on access (D3, D4 on #278; the
    precedent is `RegressionResults` of statsmodels). The arrays are read-only copies.

    The weights are those the caller passed (all 1 gives n_eff = n): they say how much a
    return counts, not how precise it is. So they enter the diagnostics of the regression
    only by their ratios (Stata's `aweight`), the standard errors are robust, and the four
    properties of the residual returns (`residual_return_skewness` to
    `squared_residual_return_autocorrelation`) count every return with a positive weight
    once (#280). A return with weight 0 is excluded from every diagnostic, as if its row
    were dropped: it does not count for the degrees of freedom, and the neighbours of an
    excluded return become a lag-1 pair; `residual_returns` keeps its row. The diagnostics
    need p > 1 + m, with p the number of returns with a positive weight, and returns that
    are not constant.
    """

    # The inputs of the fit: (n, k) and (n, m).
    returns: NDArray[np.float64]
    factor_returns: NDArray[np.float64]
    # (n,), the weights the caller passed.
    weights: NDArray[np.float64]
    # (k,) and (k, m), the loadings in the order of the factors.
    constants: NDArray[np.float64]
    loadings: NDArray[np.float64]
    # (n, k).
    residual_returns: NDArray[np.float64]

    def __post_init__(self) -> None:
        for field in fields(self):
            copy = getattr(self, field.name).copy()
            copy.setflags(write=False)
            object.__setattr__(self, field.name, copy)

    @property
    def effective_sample_size(self) -> float:
        """n_eff = (Σw)² / Σw² (Kish 1965): the number of equally weighted returns whose
        weighted mean has the same variance."""
        total = float(self.weights.sum())
        return total * total / float(self.weights @ self.weights)

    @property
    def r_squared(self) -> NDArray[np.float64]:
        """Per instrument (k,): the weighted R², 1 - Σwe² / Σw(r - r̄)², with the weighted
        mean r̄."""
        centred = self.returns - np.average(self.returns, axis=0, weights=self.weights)
        unexplained = self.weights @ self.residual_returns**2
        ratio: NDArray[np.float64] = unexplained / (self.weights @ centred**2)
        return 1 - ratio

    @property
    def residual_standard_deviation(self) -> NDArray[np.float64]:
        """Per instrument (k,): √(Σwe² / Σw · p / (p - 1 - m)), in the unit of the returns,
        with p the number of returns with a positive weight."""
        mean_square = np.average(self.residual_returns**2, axis=0, weights=self.weights)
        deviation: NDArray[np.float64] = np.sqrt(mean_square * self._degrees_of_freedom_factor)
        return deviation

    @property
    def constant_standard_errors(self) -> NDArray[np.float64]:
        """The HC1 standard errors of `constants` (k,)."""
        return self._standard_errors()[:, 0]

    @property
    def loading_standard_errors(self) -> NDArray[np.float64]:
        """The HC1 standard errors of `loadings` (k, m)."""
        return self._standard_errors()[:, 1:]

    @property
    def residual_return_skewness(self) -> NDArray[np.float64]:
        """Per instrument (k,): m₃ / m₂^1.5 of the residual returns, with the central
        moments m_j = mean((e - ē)^j)."""
        return self._standardized_moment(3)

    @property
    def residual_return_excess_kurtosis(self) -> NDArray[np.float64]:
        """Per instrument (k,): m₄ / m₂² - 3 of the residual returns, 0 for a normal
        distribution."""
        return self._standardized_moment(4) - 3

    @property
    def residual_return_autocorrelation(self) -> NDArray[np.float64]:
        """Per instrument (k,): the lag-1 sample autocorrelation of the residual returns."""
        return _lag_1_autocorrelation(self._kept_residual_returns)

    @property
    def squared_residual_return_autocorrelation(self) -> NDArray[np.float64]:
        """Per instrument (k,): the lag-1 sample autocorrelation of the squared residual
        returns (McLeod and Li 1983); positive if volatility clusters."""
        return _lag_1_autocorrelation(self._kept_residual_returns**2)

    @property
    def _kept_residual_returns(self) -> NDArray[np.float64]:
        """The residual returns of the returns with a positive weight, in order."""
        kept: NDArray[np.float64] = self.residual_returns[self.weights > 0]
        return kept

    @property
    def _degrees_of_freedom_factor(self) -> float:
        # The returns with a positive weight; `int` keeps a division by zero at positive =
        # 1 + m an error, as with a row count.
        positive, m = int(np.count_nonzero(self.weights)), self.factor_returns.shape[1]
        factor: float = positive / (positive - 1 - m)
        return factor

    def _standard_errors(self) -> NDArray[np.float64]:
        """Per instrument (row) the HC1 standard errors (MacKinnon and White 1985) of the
        constant and the loadings. With X = [1, factor returns], the covariance matrix is
        p / (p - 1 - m) · (X'WX)⁻¹ X'W diag(e²) WX (X'WX)⁻¹, with p the number of returns with a
        positive weight."""
        root = np.sqrt(self.weights)[:, None]
        # (X'WX)⁻¹ X'W^½, one row per coefficient.
        inverse = np.linalg.pinv(_weighted_design(self.factor_returns, self.weights))
        variances = inverse**2 @ (self.residual_returns * root) ** 2
        errors: NDArray[np.float64] = np.sqrt(variances * self._degrees_of_freedom_factor)
        return errors.T

    def _standardized_moment(self, order: int) -> NDArray[np.float64]:
        residuals = self._kept_residual_returns
        centred = residuals - residuals.mean(axis=0)
        variance = (centred**2).mean(axis=0)
        moment: NDArray[np.float64] = (centred**order).mean(axis=0) / variance ** (order / 2)
        return moment


def _lag_1_autocorrelation(values: NDArray[np.float64]) -> NDArray[np.float64]:
    """Per column Σ(x_t - x̄)(x_{t-1} - x̄) / Σ(x_t - x̄)², with one mean and the full sum of
    squares (Box and Jenkins)."""
    centred = values - values.mean(axis=0)
    ratio: NDArray[np.float64] = (centred[1:] * centred[:-1]).sum(axis=0) / (centred**2).sum(axis=0)
    return ratio


def _weighted_design(
    factor_returns: NDArray[np.float64], weights: NDArray[np.float64]
) -> NDArray[np.float64]:
    """The design matrix [1, factor returns], each row times the root of its weight."""
    design = np.column_stack([np.ones(len(weights)), factor_returns])
    weighted: NDArray[np.float64] = design * np.sqrt(weights)[:, None]
    return weighted


def _check_weights(weights: NDArray[np.float64], n: int) -> None:
    """Refuse weights that are not one value per return, not finite or negative, each with
    its own `ValueError`."""
    if weights.shape != (n,):
        raise ValueError(
            f"weights must hold one value per return ({n}), got an array of shape {weights.shape}"
        )
    if not np.all(np.isfinite(weights)):
        raise ValueError("weights must be finite")
    if np.any(weights < 0):
        raise ValueError("weights must be >= 0")


def fit_factor_model(
    returns: NDArray[np.float64],
    factor_returns: NDArray[np.float64],
    weights: NDArray[np.float64],
    min_observations: int,
) -> FactorModelFit | None:
    """Per instrument (column of `returns`) the weighted least-squares regression of its
    return on a constant and the factor returns, or None if the fit is invalid.

    The rows are returns, oldest first, with one weight each (`decay_weights`,
    `equal_weights`); the fit knows no weighting scheme. A weight may be 0: the return is
    excluded, as if its row were dropped (see `FactorModelFit`). Weights that are not one
    value per return, not finite or negative are refused with a `ValueError`, before the
    returns are counted. The returns and factor returns must be finite, also those of a
    return with weight 0; the fit does not drop rows itself.
    Invalid with fewer than `min_observations` returns with a positive weight (D1 on #214;
    D2 on #278), or if the
    rank of the weighted design matrix [1, factor returns] is below 1 + the number of factors
    (D2 on #195): a factor with constant returns, exactly collinear factors, or too few
    returns. Then the split between constant and loadings is not unique, and the frozen split
    drives the residuals at later decisions.
    """
    _check_weights(weights, len(returns))
    if np.count_nonzero(weights) < min_observations:
        return None
    design = _weighted_design(factor_returns, weights)
    weighted_returns = returns * np.sqrt(weights)[:, None]
    coefficients, _, rank, _ = np.linalg.lstsq(design, weighted_returns, rcond=None)
    if rank < design.shape[1]:
        return None
    constants, loadings = coefficients[0], coefficients[1:].T
    return FactorModelFit(
        returns=returns,
        factor_returns=factor_returns,
        weights=weights,
        constants=constants,
        loadings=loadings,
        residual_returns=residual_returns(returns, factor_returns, constants, loadings),
    )


def residual_returns(
    returns: NDArray[np.float64],
    factor_returns: NDArray[np.float64],
    constants: NDArray[np.float64],
    loadings: NDArray[np.float64],
) -> NDArray[np.float64]:
    """The residual returns (glossary) of the instruments (columns of `returns`): their
    returns minus the constants and the loadings times the factor returns. `constants` and
    `loadings` are those of a `FactorModelFit`; the returns may be other ones than the fit's.
    """
    # One product per instrument: the matrix product of all of them at once can round the
    # last bit differently, which would change the fingerprints of stored runs.
    return np.column_stack(
        [
            column - constant - factor_returns @ loading
            for column, constant, loading in zip(returns.T, constants, loadings, strict=True)
        ]
    )


def window_cumulative_residual_returns(fit: FactorModelFit) -> NDArray[np.float64]:
    """The cumulative residual returns of the fit's window, one row per valid session of
    it and one column per instrument: row 0 is 0 (the window's first valid session), row k
    the sum of the first k residual returns (D2 on #214)."""
    cumulative = np.cumsum(fit.residual_returns, axis=0)
    result: NDArray[np.float64] = np.vstack([np.zeros((1, cumulative.shape[1])), cumulative])
    return result


def cumulative_residual_returns(
    index: NDArray[np.float64],
    valid_rows: NDArray[np.bool_],
    leg_columns: Sequence[int],
    factors: int,
    view_sessions: Sequence[Session],
    factor_model: Fit[FactorModelFit],
    anchor_session: Session,
    anchor_values: tuple[float, ...],
    sessions: int,
) -> tuple[NDArray[np.float64], NDArray[np.bool_]]:
    """The cumulative residual returns of the legs (the columns `leg_columns` of `index`; the
    last `factors` columns are the factors) under the `factor_model` fit over the last
    `sessions` calendar sessions of the data view (rows), NaN where a session is invalid, and
    the validity mask of those rows.

    `index` is the total-return index of all sessions `view_sessions` of the data view, NaN
    outside a column's window (#395), and `valid_rows` the validity of each of its rows: the
    caller applies `valid_sessions` to the columns whose closes a session needs, so the sector's
    columns for a sector's cumulative residual returns and the two legs' and the sector's
    factors for a pair's (#396). A leg outside its window has NaN cumulative residual returns.
    The cumulative residual returns are anchored at `anchor_session` with the legs' values
    `anchor_values` there, one per leg (D14 on #212; D4 on #215): at a valid session s at or
    after the anchor, the anchor value plus the residual returns, under the fit's constants and
    loadings, that end after the anchor up to s; before the anchor, the anchor value minus
    the residual returns that end after s up to the anchor.
    """
    anchor = view_sessions.index(anchor_session)
    first = max(len(view_sessions) - sessions, 0)
    start = min(anchor, first)
    window = index[start:]
    valid = valid_rows[start:]
    returns, ends = log_returns(window, valid)
    parameters = factor_model.parameters
    legs = len(anchor_values)
    residuals = residual_returns(
        returns[:, list(leg_columns)],
        # A slice, not a copy: the matrix product with a strided view rounds as before #395.
        returns[:, returns.shape[1] - factors :],
        parameters.constants,
        parameters.loadings,
    )
    anchor_cumulative_residual_returns = np.array(anchor_values)
    # Rows of `window`; the returns are ordered by the row they end at.
    anchor_row = anchor - start
    after_anchor = int(np.searchsorted(ends, anchor_row, side="right"))
    cumulative_residual_returns = np.full((len(window), legs), np.nan)
    for row in np.flatnonzero(valid[first - start :]) + (first - start):
        through_row = int(np.searchsorted(ends, row, side="right"))
        if row >= anchor_row:
            cumulative_residual_returns[row] = anchor_cumulative_residual_returns + residuals[
                after_anchor:through_row
            ].sum(axis=0)
        else:
            cumulative_residual_returns[row] = anchor_cumulative_residual_returns - residuals[
                through_row:after_anchor
            ].sum(axis=0)
    return cumulative_residual_returns[first - start :], valid[first - start :]


@dataclass(frozen=True, slots=True)
class LevelFit:
    """A valid level fit: the hedge ratio and the spread's mean and sample standard
    deviation, in levels whatever series the hedge ratio was fitted on (D6 on #161; #413)."""

    hedge_ratio: float
    mean: float
    standard_deviation: float


class HedgeKind(StrEnum):
    """The estimator of the hedge ratio, the `hedge` group's `kind` (#413)."""

    # OLS with intercept of the first leg on the second.
    OLS = "ols"
    # The first principal component of both legs, centred.
    PCA = "pca"


class FitOn(StrEnum):
    """The series the hedge ratio is fitted on, the `hedge` group's `fit_on` (#413;
    glossary: Level)."""

    LEVELS = "levels"
    # The changes of the levels between consecutive valid sessions, one multi-session
    # change over invalid ones.
    RETURNS = "returns"


def fit_levels(
    levels: NDArray[np.float64], valid: NDArray[np.bool_], min_observations: int
) -> LevelFit | None:
    """The level fit of a window by OLS on levels (`fit_hedge` with `"ols"` on `"levels"`),
    or None if the fit is invalid (D2, D8 on #161)."""
    return fit_hedge(levels, valid, HedgeKind.OLS, FitOn.LEVELS, min_observations)


def fit_hedge(
    levels: NDArray[np.float64],
    valid: NDArray[np.bool_],
    kind: HedgeKind,
    fit_on: FitOn,
    min_observations: int,
) -> LevelFit | None:
    """The level fit of a window with the hedge ratio of the estimator `kind` fitted on
    `fit_on`, or None if the fit is invalid (D2, D8 on #161; #413).

    `levels` holds one row per session and one column per leg (first, second), `valid`
    the sessions to use. Pure: only the valid sessions are used (pairwise deletion). Under
    `"returns"` the observations are the changes between consecutive valid sessions, one
    multi-session change over invalid ones, so n valid levels give n - 1 returns. Invalid
    with fewer than `min_observations` observations, if a leg's observations are all equal
    (detected on the inputs, since the mean of equal floats need not equal them), if the
    estimator has no hedge ratio (`pca_hedge_ratio`), or if the spread's standard deviation
    is 0. The spread's mean and standard deviation are those of the valid levels.
    """
    rows = levels[valid]
    match fit_on:
        case FitOn.LEVELS:
            observations = rows
        case FitOn.RETURNS:
            observations = np.diff(rows, axis=0)
        case _:
            assert_never(fit_on)
    if len(observations) < min_observations:
        return None
    first, second = observations[:, 0], observations[:, 1]
    if np.ptp(first) == 0:
        return None
    if np.ptp(second) == 0:
        return None
    hedge_ratio: float | None
    match kind:
        case HedgeKind.OLS:
            dx = second - second.mean()
            hedge_ratio = float(dx @ (first - first.mean()) / (dx @ dx))
        case HedgeKind.PCA:
            hedge_ratio = pca_hedge_ratio(observations)
        case _:
            assert_never(kind)
    if hedge_ratio is None:
        return None
    spread = rows[:, 0] - hedge_ratio * rows[:, 1]
    standard_deviation = float(spread.std(ddof=1))
    if standard_deviation == 0:
        return None
    return LevelFit(hedge_ratio, float(spread.mean()), standard_deviation)


def pca_hedge_ratio(observations: NDArray[np.float64]) -> float | None:
    """The hedge ratio v₁ / v₂ of the first principal component v of the centred
    observations (one row each, one column per leg), from the singular value decomposition,
    or None if there is none (#413).

    None if the first component is not unique, σ₁ - σ₂ <= tol · σ₁, or the second leg's
    component is zero, |v₂| <= tol, with tol = max(n, 2) · eps for n observations: numpy's
    default rank tolerance (`matrix_rank`, `lstsq` with `rcond=None`). There is no bound on
    |β|. The caller has checked that neither leg is constant."""
    centred = observations - observations.mean(axis=0)
    _, singular_values, components = np.linalg.svd(centred, full_matrices=False)
    tolerance = max(len(observations), 2) * float(np.finfo(np.float64).eps)
    first, second = float(singular_values[0]), float(singular_values[1])
    if first - second <= tolerance * first:
        return None
    v1, v2 = float(components[0, 0]), float(components[0, 1])
    if abs(v2) <= tolerance:
        return None
    return v1 / v2


@dataclass(frozen=True, slots=True)
class CointegrationTest:
    """An Engle-Granger test of one candidate pair: its level fit, the number of valid
    levels it used, the augmented Dickey-Fuller statistic of the spread and its MacKinnon
    p-value."""

    level_fit: LevelFit
    observations: int
    statistic: float
    p_value: float

    @property
    def hedge_ratio(self) -> float:
        """The level fit's hedge ratio."""
        return self.level_fit.hedge_ratio


def engle_granger(
    levels: NDArray[np.float64], valid: NDArray[np.bool_], lags: int, min_observations: int
) -> CointegrationTest | None:
    """The Engle-Granger test of the first leg's level against the second's over a window, or
    None if its level fit (`fit_levels`) is invalid (#318).

    `levels` holds one row per session and one column per leg (first, second), `valid` the
    sessions to use. Step 1 is the level fit: OLS with intercept of the first leg on the
    second. Step 2 is the augmented Dickey-Fuller regression without constant on the spread
    minus the level fit's mean at the valid sessions, with `lags` lagged differences (not
    chosen by an information criterion), consecutive valid sessions treated as consecutive.
    The p-value is MacKinnon's (1994) asymptotic one for two variables with a constant.

    The caller keeps `min_observations` at least 2 · `lags` + 3: below that, the regression
    has no degrees of freedom and statsmodels raises.
    """
    fit = fit_levels(levels, valid, min_observations)
    if fit is None:
        return None
    rows = levels[valid]
    residual = rows[:, 0] - fit.hedge_ratio * rows[:, 1] - fit.mean
    statistic = float(
        adfuller(residual, maxlag=lags, autolag=None, regression="n", result_object=False)[0]
    )
    p_value = float(mackinnonp(statistic, regression="c", N=2))
    return CointegrationTest(fit, len(rows), statistic, p_value)


def spread(
    levels: NDArray[np.float64], valid: NDArray[np.bool_], hedge: Fit[LevelFit]
) -> tuple[NDArray[np.float64], NDArray[np.bool_]]:
    """The spread level₁ - β · level₂ of both legs' levels (columns) under the `hedge` fit's
    hedge ratio, one value per row, NaN where a session is invalid, and the validity mask
    as given. Computed only at the valid rows."""
    values = np.full(len(valid), np.nan)
    rows = levels[valid]
    values[valid] = rows[:, 0] - hedge.parameters.hedge_ratio * rows[:, 1]
    return values, valid


def _window_values(
    values: NDArray[np.float64], valid: NDArray[np.bool_], min_observations: int
) -> NDArray[np.float64] | None:
    """The values at the valid sessions of a window, or None if they give no moments
    (D15 on #212): fewer than `min_observations`, or all equal."""
    window = values[valid]
    if len(window) < min_observations:
        return None
    # Detected on the inputs: the mean of equal floats need not equal them (D8 on #161).
    # Otherwise the standard deviation is positive (D5 on #215).
    if np.ptp(window) == 0:
        return None
    return window


def rolling_moments(
    values: NDArray[np.float64], valid: NDArray[np.bool_], min_observations: int
) -> tuple[float, float] | None:
    """Mean and sample standard deviation (ddof 1) of the spread values at the valid
    sessions of the window, or None if they give no z-score (D15 on #212)."""
    window = _window_values(values, valid, min_observations)
    if window is None:
        return None
    return float(window.mean()), float(window.std(ddof=1))


def ewm_moments(
    values: NDArray[np.float64], valid: NDArray[np.bool_], half_life: int, min_observations: int
) -> tuple[float, float] | None:
    """The weighted mean and weighted standard deviation of the spread values at the valid
    sessions of the window, with the weights 0.5^(age / `half_life`), age in calendar
    sessions to the window's last session, or None if they give no z-score (D15 on #212)."""
    window = _window_values(values, valid, min_observations)
    if window is None:
        return None
    ages = len(valid) - 1 - np.flatnonzero(valid)
    weights = decay_weights(ages, half_life)
    v1, v2 = weights.sum(), (weights * weights).sum()
    mean = float(weights @ window / v1)
    deviations = window - mean
    # The reliability-weight correction V1² / (V1² - V2) of the variance weights @ d² / V1.
    variance = float(weights @ (deviations * deviations) * v1 / (v1 * v1 - v2))
    return mean, float(np.sqrt(variance))


def z_score(value: float, mean: float, standard_deviation: float) -> float:
    """The z-score (value - mean) / standard deviation."""
    return float((value - mean) / standard_deviation)
