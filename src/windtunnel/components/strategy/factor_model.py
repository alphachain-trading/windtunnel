"""The factor model of the StatArb pair strategy (glossary: Factor, Residual return; D4,
D11, D14 on #19; #195), plain library code a strategy calls (ADR 0005); not a component
path. It stays the strategy's own building block until a second strategy needs it (D12 on
#19); for the demos the fit is public from `windtunnel.components` until #279 (#280).

Pure functions on arrays: the log returns of the total-return index between consecutive
valid sessions, one weighted least-squares regression per instrument with decay weights, and
the residual returns for given constants and loadings. Window, anchor, level fit and signal
belong to the strategy (D4 on #195). The parameter group `factor_model` is parsed here
(module `param_groups`; #213).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray

from windtunnel.components.strategy.param_groups import group_param
from windtunnel.kernel import ParamValue, int_param

_WLS: Final = "wls"
_WLS_KEYS: Final = frozenset(
    {"kind", "factors", "return_type", "lookback", "min_observations", "half_life"}
)
# The only return type so far (D1 on #195); another enters when it is implemented.
_RETURN_TYPES: Final = ("log",)


@dataclass(frozen=True, slots=True)
class FactorModelParams:
    """The parameter group `factor_model` of kind `"wls"`, the only kind so far (D3 on
    #212), with `return_type` `"log"`, the only value so far: the factors, the regression
    window in returns (the last `lookback` + 1 calendar sessions), the returns in it a
    refit needs, and the decay half-life in calendar sessions."""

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


def factor_model_param(value: ParamValue, pair: tuple[str, str]) -> FactorModelParams:
    """The parameter group `factor_model` (module `param_groups`): `kind` `"wls"`;
    `factors` a non-empty array of distinct instrument IDs, none of them a leg of `pair`
    (D4, D6 on #19); `lookback` an int; `min_observations` an int with number of factors
    + 2 ≤ `min_observations` ≤ `lookback`; `half_life` an int ≥ 1 (D3 on #195);
    `return_type` `"log"` (D1 on #195). Refuses anything else with a `ValueError`."""
    return group_param(
        value, "factor_model", {_WLS: _WLS_KEYS}, lambda group: _factor_model(group, pair)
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
    half_life = int_param(group["half_life"], "half_life")
    if half_life < 1:
        raise ValueError(f"half_life must be >= 1, got {half_life!r}")
    return_type = group["return_type"]
    if not isinstance(return_type, str) or return_type not in _RETURN_TYPES:
        raise ValueError(f"return_type must be one of {list(_RETURN_TYPES)}, got {return_type!r}")
    return FactorModelParams(factors, lookback, min_observations, half_life)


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
    returns, oldest first (D3 on #278). The arrays are read-only copies."""

    # The inputs of the fit: (n, k) and (n, m).
    returns: NDArray[np.float64]
    factor_returns: NDArray[np.float64]
    # (n,), 0.5^(age / half-life).
    weights: NDArray[np.float64]
    # (k,) and (k, m), the loadings in the order of the factors.
    constants: NDArray[np.float64]
    loadings: NDArray[np.float64]
    # (n, k).
    residual_returns: NDArray[np.float64]


def _design(factor_returns: NDArray[np.float64]) -> NDArray[np.float64]:
    """The design matrix [1, factor returns]."""
    return np.column_stack([np.ones(len(factor_returns)), factor_returns])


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


def fit_factor_model(
    returns: NDArray[np.float64],
    factor_returns: NDArray[np.float64],
    ages: NDArray[np.intp],
    half_life: int,
    min_observations: int,
) -> FactorModelFit | None:
    """Per instrument (column of `returns`) the weighted least-squares regression of its
    return on a constant and the factor returns, or None if the fit is invalid.

    The rows are returns, oldest first. The weight of a return is 0.5^(age / `half_life`),
    its age in calendar sessions from its end session to the refit session (D4, D11 on #19).
    Invalid with fewer than `min_observations` returns (D1 on #214; D2 on #278), or if the
    rank of the weighted design matrix [1, factor returns] is below 1 + the number of factors
    (D2 on #195): a factor with constant returns, exactly collinear factors, or too few
    returns. Then the split between constant and loadings is not unique, and the frozen split
    drives the residuals at later decisions.
    """
    if len(returns) < min_observations:
        return None
    weights = 0.5 ** (ages / half_life)
    root = np.sqrt(weights)[:, None]
    design = _design(factor_returns)
    coefficients, _, rank, _ = np.linalg.lstsq(design * root, returns * root, rcond=None)
    if rank < design.shape[1]:
        return None
    constants, loadings = coefficients[0], coefficients[1:].T.copy()
    residuals = residual_returns(returns, factor_returns, constants, loadings)
    return FactorModelFit(
        *map(_read_only_copy, (returns, factor_returns, weights, constants, loadings, residuals))
    )


def _read_only_copy(values: NDArray[np.float64]) -> NDArray[np.float64]:
    copy = values.copy()
    copy.setflags(write=False)
    return copy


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
