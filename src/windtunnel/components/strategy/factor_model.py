"""The factor model of the StatArb pair strategy (glossary: Factor, Residual return; D4,
D11, D14 on #19; #195), plain library code a strategy calls (ADR 0005); not a component
path. It stays the strategy's own building block until a second strategy needs it (D12 on
#19); for the demos the fit is public from `windtunnel.components` until #279 (#280).

Pure functions on arrays: the log returns of the total-return index between consecutive
valid sessions, one weighted least-squares regression per instrument with the given
weights (`decay_weights`, `equal_weights`) and its diagnostics, and the residual returns for
given constants and loadings. Window, anchor, level fit and signal belong to the strategy
(D4 on #195). The parameter group `factor_model` is parsed here (module `param_groups`;
#213).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields
from typing import Final

import numpy as np
from numpy.typing import NDArray

from windtunnel.components.strategy.param_groups import group_param
from windtunnel.kernel import ParamValue, int_param

_WLS: Final = "wls"
_WLS_KEYS: Final = frozenset(
    {"kind", "factors", "return_type", "lookback", "min_observations", "half_life"}
)
_OLS: Final = "ols"
_OLS_KEYS: Final = frozenset({"kind", "factors", "return_type", "lookback", "min_observations"})
# The only return type so far (D1 on #195); another enters when it is implemented.
_RETURN_TYPES: Final = ("log",)


@dataclass(frozen=True, slots=True)
class WlsFactorModel:
    """The parameter group `factor_model` of kind `"wls"` (D3 on #212), with `return_type`
    `"log"`, the only value so far: the factors, the regression window in returns (the last
    `lookback` + 1 calendar sessions), the returns in it a refit needs, and the decay
    half-life in calendar sessions."""

    factors: tuple[str, ...]
    lookback: int
    min_observations: int
    half_life: int

    def normalized(self) -> Mapping[str, ParamValue]:
        """The group in its normalized form, `kind` and `return_type` included."""
        return {
            "kind": _WLS,
            "factors": self.factors,
            "return_type": _RETURN_TYPES[0],
            "lookback": self.lookback,
            "min_observations": self.min_observations,
            "half_life": self.half_life,
        }


@dataclass(frozen=True, slots=True)
class OlsFactorModel:
    """The parameter group `factor_model` of kind `"ols"` (#286): as `WlsFactorModel` with
    unit weights, so without `half_life`."""

    factors: tuple[str, ...]
    lookback: int
    min_observations: int

    def normalized(self) -> Mapping[str, ParamValue]:
        """The group in its normalized form, `kind` and `return_type` included."""
        return {
            "kind": _OLS,
            "factors": self.factors,
            "return_type": _RETURN_TYPES[0],
            "lookback": self.lookback,
            "min_observations": self.min_observations,
        }


type FactorModelParams = WlsFactorModel | OlsFactorModel


def factor_model_param(value: ParamValue, pair: tuple[str, str]) -> FactorModelParams:
    """The parameter group `factor_model` (module `param_groups`): `kind` `"wls"` (decay
    weights) or `"ols"` (unit weights, no `half_life`); `factors` a non-empty array of
    distinct instrument IDs, none of them a leg of `pair` (D4, D6 on #19); `lookback` an
    int; `min_observations` an int with number of factors + 2 ≤ `min_observations` ≤
    `lookback`; under `"wls"` `half_life` an int ≥ 1 (D3 on #195); `return_type` `"log"`
    (D1 on #195). Refuses anything else with a `ValueError`."""
    return group_param(
        value,
        "factor_model",
        {_WLS: _WLS_KEYS, _OLS: _OLS_KEYS},
        lambda group: _factor_model(group, pair),
    )


def _factor_model(group: Mapping[str, ParamValue], pair: tuple[str, str]) -> FactorModelParams:
    factors = _factors(group["factors"], pair)
    lookback = int_param(group["lookback"], "lookback")
    min_observations = int_param(group["min_observations"], "min_observations")
    # Enough returns for a residual with a nonzero degree of freedom after the constant
    # and the loadings; with at least one factor also enough for the level fit (D5 on
    # #213). This also bounds `lookback` from below.
    lower = len(factors) + 2
    if not lower <= min_observations <= lookback:
        raise ValueError(
            f"min_observations must satisfy number of factors + 2 = {lower} <= "
            f"min_observations <= lookback ({lookback}), got {min_observations!r}"
        )
    if group["kind"] == _OLS:
        _check_return_type(group["return_type"])
        return OlsFactorModel(factors, lookback, min_observations)
    half_life = int_param(group["half_life"], "half_life")
    if half_life < 1:
        raise ValueError(f"half_life must be >= 1, got {half_life!r}")
    _check_return_type(group["return_type"])
    return WlsFactorModel(factors, lookback, min_observations, half_life)


def _check_return_type(return_type: ParamValue) -> None:
    if not isinstance(return_type, str) or return_type not in _RETURN_TYPES:
        raise ValueError(f"return_type must be one of {list(_RETURN_TYPES)}, got {return_type!r}")


def _factors(value: ParamValue, pair: tuple[str, str]) -> tuple[str, ...]:
    """The key `factors`: a non-empty array of distinct instrument IDs, none of them a leg
    (D4, D6 on #19). Refuses anything else with a `ValueError`."""
    if not (isinstance(value, tuple) and value and all(isinstance(i, str) for i in value)):
        raise ValueError(f"factors must be a non-empty array of instrument IDs, got {value!r}")
    factors = tuple(str(i) for i in value)
    if len(set(factors)) != len(factors):
        raise ValueError(f"factors must hold distinct instrument IDs, got {value!r}")
    if set(factors) & set(pair):
        raise ValueError(f"factors must not hold a leg of the pair {pair!r}, got {value!r}")
    return factors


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
    """The decay weights 0.5^(age / `half_life`) of returns of these ages in calendar
    sessions, from the end session of the return to the refit session (D4, D11 on #19). The
    rule `half_life` >= 1 is checked where the parameter is parsed."""
    weights: NDArray[np.float64] = 0.5 ** (ages / half_life)
    return weights


def equal_weights(n: int) -> NDArray[np.float64]:
    """The weight 1 for each of n returns (ordinary least squares)."""
    return np.ones(n)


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
