"""The level fit's four estimators of the hedge ratio (#413): OLS or PCA, on levels or on
their returns (glossary: Level). Unit tests of the feature function; the strategies' use of it
is tested through Run in `test_known_answer_hedge`, `test_pairs_trading` and
`test_pair_selection`.

Known answer: on seed 0 of each design of `tests.synthetic_hedge`, at the refit sessions of
the run in `test_known_answer_hedge` (the period's first session and the last session of each
month), the design's own estimator recovers β within TOLERANCE, and the named faulty estimator
misses it by more at some refit. The tolerances are the largest error of the right estimator
over seeds 0-9999 at those sessions, rounded up to two decimals; on every one of those seeds
the faulty estimator misses by more (Monte Carlo script in the PR of #413):

| design          | largest error | faulty estimator | its smallest miss |
| ols on levels   | 0.17583       | ols on returns   | 0.28457           |
| ols on returns  | 0.20950       | pca on returns   | 0.38422           |
| pca on levels   | 0.13806       | ols on returns   | 1.12471           |
| pca on returns  | 0.58043       | ols on returns   | 0.64894           |

A faulty estimator's miss is the largest over the refits of a seed; its smallest over the
seeds is above the tolerance.
"""

from __future__ import annotations

from datetime import date
from typing import Final

import numpy as np
import pytest
from numpy.typing import NDArray

from tests.synthetic_hedge import DESIGNS, HEDGE_RATIO, Design, design_levels
from tests.synthetic_pair import weekdays
from windtunnel.components.strategy.features import FitOn, HedgeKind, fit_hedge

OLS, PCA = HedgeKind.OLS, HedgeKind.PCA
LEVELS, RETURNS = FitOn.LEVELS, FitOn.RETURNS

COUNT: Final = 1100
PERIOD_START: Final = 510
LOOKBACK: Final = 500
SESSIONS: Final = weekdays(date(2020, 1, 6), COUNT)
TOLERANCE: Final[dict[Design, float]] = {
    (OLS, LEVELS): 0.18,
    (OLS, RETURNS): 0.21,
    (PCA, LEVELS): 0.14,
    (PCA, RETURNS): 0.59,
}
FAULTY: Final[dict[Design, Design]] = {
    (OLS, LEVELS): (OLS, RETURNS),
    (OLS, RETURNS): (PCA, RETURNS),
    (PCA, LEVELS): (OLS, RETURNS),
    (PCA, RETURNS): (OLS, RETURNS),
}


def refit_rows() -> list[int]:
    """The rows of the run's refit sessions: the period's first and each month's last."""
    # The snapshot's last session ends no month: the calendar has no session after it.
    month_ends = {
        i for i in range(PERIOD_START, COUNT - 1) if SESSIONS[i + 1].month != SESSIONS[i].month
    }
    return sorted({PERIOD_START} | month_ends)


def window_sessions(fit_on: FitOn) -> int:
    """The hedge window in sessions: `lookback` levels, or `lookback` returns."""
    return LOOKBACK + (1 if fit_on is RETURNS else 0)


def hedge_ratios(levels: NDArray[np.float64], estimator: Design) -> list[float]:
    """The hedge ratio of `estimator` at every refit row of the run, over its full window."""
    kind, fit_on = estimator
    span = window_sessions(fit_on)
    ratios = []
    for end in refit_rows():
        window = levels[end + 1 - span : end + 1]
        fit = fit_hedge(window, np.ones(len(window), dtype=np.bool_), kind, fit_on, LOOKBACK)
        assert fit is not None
        ratios.append(fit.hedge_ratio)
    return ratios


@pytest.mark.parametrize("design", DESIGNS, ids=lambda d: f"{d[0]}-{d[1]}")
def test_each_estimator_recovers_the_hedge_ratio_of_its_design(design: Design) -> None:
    levels = design_levels(design, COUNT, seed=0)
    errors = [abs(r - HEDGE_RATIO) for r in hedge_ratios(levels, design)]
    assert max(errors) <= TOLERANCE[design]


@pytest.mark.parametrize("design", DESIGNS, ids=lambda d: f"{d[0]}-{d[1]}")
def test_the_faulty_estimator_misses_the_hedge_ratio_of_the_design(design: Design) -> None:
    # Otherwise the known answer would not tell the estimators apart.
    levels = design_levels(design, COUNT, seed=0)
    misses = [abs(r - HEDGE_RATIO) for r in hedge_ratios(levels, FAULTY[design])]
    assert max(misses) > TOLERANCE[design]


# --- Hand cases ------------------------------------------------------------------------------

ALL: Final = np.ones(4, dtype=np.bool_)


def test_pca_recovers_the_direction_of_orthogonal_components() -> None:
    # Rows t · (1.5, 1) + n · (1, -1.5) with t = (-2, -1, 1, 2) and n = (0.1, -0.1, -0.1, 0.1):
    # t and n are centred and orthogonal, so the covariance is var(t) (1.5, 1)(1.5, 1)' +
    # var(n) (1, -1.5)(1, -1.5)' and its first principal component is (1.5, 1): β = 1.5.
    # OLS on the same levels gives Σ x y / Σ x x = (10 · 1.5 - 0.04 · 1.5) / (10 + 0.09) =
    # 1.4827552, so the estimator is not OLS.
    t = np.array([-2.0, -1.0, 1.0, 2.0])
    n = np.array([0.1, -0.1, -0.1, 0.1])
    levels = np.column_stack([1.5 * t + n, t - 1.5 * n]) + np.array([3.0, 2.0])
    pca = fit_hedge(levels, ALL, PCA, LEVELS, 4)
    ols = fit_hedge(levels, ALL, OLS, LEVELS, 4)
    assert pca is not None and ols is not None
    assert pca.hedge_ratio == pytest.approx(1.5, rel=1e-12)
    assert ols.hedge_ratio == pytest.approx(14.94 / 10.09, rel=1e-12)


def test_the_spread_moments_stay_in_levels_under_returns() -> None:
    # Levels A = 2 · B + (0, 0.1, -0.1, 0): returns of B (1, 2, 3), of A (2.1, 3.8, 6.1); OLS
    # with intercept: Sxy = 4, Sxx = 2, β = 2. The spread A - 2 · B in levels is
    # (0, 0.1, -0.1, 0): mean 0, sd sqrt(0.02 / 3).
    second = np.array([0.0, 1.0, 3.0, 6.0])
    levels = np.column_stack([2 * second + np.array([0.0, 0.1, -0.1, 0.0]), second])
    fit = fit_hedge(levels, ALL, OLS, RETURNS, 3)
    assert fit is not None
    assert fit.hedge_ratio == pytest.approx(2.0, rel=1e-12)
    assert fit.mean == pytest.approx(0.0, abs=1e-12)
    assert fit.standard_deviation == pytest.approx(np.sqrt(0.02 / 3), rel=1e-12)


@pytest.mark.parametrize("kind", [OLS, PCA])
def test_a_leg_with_constant_returns_has_no_fit(kind: HedgeKind) -> None:
    # B rises by 1 every session: its returns are all equal, its levels are not.
    levels = np.column_stack([[0.0, 0.3, 0.1, 0.5], [0.0, 1.0, 2.0, 3.0]])
    assert fit_hedge(levels, ALL, kind, RETURNS, 3) is None
    assert fit_hedge(levels, ALL, kind, LEVELS, 4) is not None


def test_pca_without_a_unique_first_component_has_no_fit() -> None:
    # Centred A = (1, -1, 1, -1), B = (1, 1, -1, -1): equal variances, zero covariance; every
    # direction is a first principal component.
    levels = np.column_stack([[1.0, -1.0, 1.0, -1.0], [1.0, 1.0, -1.0, -1.0]])
    assert fit_hedge(levels, ALL, PCA, LEVELS, 4) is None


def test_pca_with_a_zero_second_leg_component_has_no_fit() -> None:
    # As above with A doubled: zero covariance and var(A) > var(B), so the first principal
    # component is (1, 0) and β = v₁ / v₂ does not exist. OLS on the same levels has β 0.
    levels = np.column_stack([[2.0, -2.0, 2.0, -2.0], [1.0, 1.0, -1.0, -1.0]])
    assert fit_hedge(levels, ALL, PCA, LEVELS, 4) is None
    ols = fit_hedge(levels, ALL, OLS, LEVELS, 4)
    assert ols is not None and ols.hedge_ratio == 0.0


# The tolerance tol = max(n, 2) · eps of `pca_hedge_ratio`, 4 · eps for these four rows. The
# two cases below perturb the exact ones above by a few eps, so the computed quantity is
# nonzero only by rounding and inside tol; each asserts that precondition, since it depends
# on LAPACK. An exact comparison (σ₁ - σ₂ < 0, v₂ == 0) would fit them.
TOLERANCE_4: Final = 4 * float(np.finfo(np.float64).eps)


def svd_of(levels: NDArray[np.float64]) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    centred = levels - levels.mean(axis=0)
    _, singular_values, components = np.linalg.svd(centred, full_matrices=False)
    return singular_values, components


def test_pca_with_singular_values_equal_up_to_rounding_has_no_fit() -> None:
    # The non-unique case with B scaled by 1 + 2 eps: σ₁ - σ₂ > 0, but within tol · σ₁; the
    # computed first component is (0, ±1), so an exact check would give β 0.
    eps = float(np.finfo(np.float64).eps)
    levels = np.column_stack([[1.0, -1.0, 1.0, -1.0], (1 + 2 * eps) * np.array([1.0, 1, -1, -1])])
    singular_values = svd_of(levels)[0]
    assert 0 < singular_values[0] - singular_values[1] <= TOLERANCE_4 * singular_values[0]
    assert fit_hedge(levels, ALL, PCA, LEVELS, 4) is None


def test_pca_with_a_second_leg_component_of_rounding_size_has_no_fit() -> None:
    # The zero-component case with leg 2 scaled to 0.01 and 2 eps · A added: a covariance of
    # the order of eps puts |v₂| at about eps, within tol; an exact check would give β ~ 1e16.
    eps = float(np.finfo(np.float64).eps)
    a = np.array([1.0, -1.0, 1.0, -1.0])
    levels = np.column_stack([2 * a, 0.01 * np.array([1.0, 1, -1, -1]) + 2 * eps * a])
    second_leg_component = abs(svd_of(levels)[1][0, 1])
    assert 0 < second_leg_component <= TOLERANCE_4
    assert fit_hedge(levels, ALL, PCA, LEVELS, 4) is None


def test_pca_keeps_the_sign_of_a_negative_hedge_ratio() -> None:
    # Rows t · (-2, 1) + n · (1, 2), t and n as above, (1, 2) orthogonal to (-2, 1): the
    # first principal component is (-2, 1), so β = -2, not flipped to +2.
    t = np.array([-2.0, -1.0, 1.0, 2.0])
    n = np.array([0.1, -0.1, -0.1, 0.1])
    levels = np.column_stack([-2.0 * t + n, t + 2.0 * n])
    fit = fit_hedge(levels, ALL, PCA, LEVELS, 4)
    assert fit is not None
    assert fit.hedge_ratio == pytest.approx(-2.0, rel=1e-12)
