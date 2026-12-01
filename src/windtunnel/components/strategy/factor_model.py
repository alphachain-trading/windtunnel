"""The factor model of the StatArb pair strategy (glossary: Factor, Residual return; D4,
D11, D14 on #19; #195), plain library code a strategy calls (ADR 0005); not a component
path. It stays the strategy's own building block until a second strategy needs it (D12 on
#19).

Pure functions on arrays: the log returns of the total-return index between consecutive
valid sessions, one weighted least-squares regression per leg with decay weights, and the
residual returns for a given constant and loadings. Window, anchor, level fit and signal
belong to the strategy (D4 on #195).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray


@dataclass(frozen=True, slots=True)
class FactorFit:
    """One leg's regression: the constant and the loadings, in the order of the factors."""

    constant: float
    loadings: tuple[float, ...]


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
    leg_returns: NDArray[np.float64],
    factor_returns: NDArray[np.float64],
    ages: NDArray[np.intp],
    half_life: int,
) -> tuple[FactorFit, ...] | None:
    """Per leg (column of `leg_returns`) the weighted least-squares regression of its
    return on a constant and the factor returns, or None if the fit is invalid.

    The weight of a return is 0.5^(age / `half_life`), its age in calendar sessions from
    its end session to the refit session (D4, D11 on #19). Invalid if the rank of the
    weighted design matrix [1, factor returns] is below 1 + the number of factors (D2 on
    #195): a factor with constant returns, exactly collinear factors, or too few returns.
    Then the split between constant and loadings is not unique, and the frozen split
    drives the residuals at later decisions.
    """
    weights = 0.5 ** (ages / half_life)
    root = np.sqrt(weights)[:, None]
    design = np.column_stack([np.ones(len(ages)), factor_returns])
    coefficients, _, rank, _ = np.linalg.lstsq(design * root, leg_returns * root, rcond=None)
    if rank < design.shape[1]:
        return None
    return tuple(
        FactorFit(float(column[0]), tuple(float(b) for b in column[1:]))
        for column in coefficients.T
    )


def residual_returns(
    leg_returns: NDArray[np.float64], factor_returns: NDArray[np.float64], fit: FactorFit
) -> NDArray[np.float64]:
    """A leg's residual returns: its returns minus the constant and the loadings times the
    factor returns (glossary: Residual return)."""
    explained = factor_returns @ np.array(fit.loadings, dtype=np.float64)
    residuals: NDArray[np.float64] = leg_returns - fit.constant - explained
    return residuals
