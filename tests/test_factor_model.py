"""The public fit of the factor model and its diagnostics (#280), called from where demos
call it. The fit's use by a strategy, and that an invalid fit there keeps the previous
state, are in `test_residual_pairs_trading`.

Two instruments against two factors over five returns with the weights of ages 10, 8, 4, 2, 0
and half-life 2 (`decay_weights`), so weights 1/32, 1/16, 1/4, 1/2, 1 (case b of
`test_residual_pairs_trading` with ages and half-life doubled, so that they are not
interchangeable). Each instrument's returns are its constant plus its loadings times the
factor returns plus designed residual returns e with Σwe = 0 and Σwfe = 0 for both factors f
(exact in fractions), so these are the result of the fit. The diagnostics come from an
independent script in exact fractions (in PR #282), which shows that each variant named at a
test changes its values.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Final

import numpy as np
import pytest
from numpy.typing import NDArray

from tests.synthetic_snapshots import build_snapshot
from windtunnel.components import (
    FactorModelFit,
    decay_weights,
    equal_weights,
    fit_factor_model,
    log_returns,
    residual_returns,
    total_return_index,
)
from windtunnel.engine import data_view, load_market_data
from windtunnel.kernel import Instrument, Session
from windtunnel.snapshot import Bar, Dividend, read_snapshot

pytestmark = pytest.mark.filterwarnings("error::RuntimeWarning")

REL: Final = 1e-9

AGES: Final = np.array([10, 8, 4, 2, 0])
WEIGHTS: Final = [1 / 32, 1 / 16, 1 / 4, 1 / 2, 1.0]
FACTOR_RETURNS: Final = np.array(
    [[0.02, -0.01], [-0.01, -0.01], [0.03, 0.03], [-0.02, -0.01], [0.0, 0.01]]
)
CONSTANTS: Final = np.array([0.001, -0.002])
LOADINGS: Final = np.array([[1.2, 0.5], [0.8, -0.3]])
RESIDUAL_RETURNS: Final = np.array(
    [
        [0.004, -0.002],
        [-0.003, 0.005],
        [-0.00125, -0.00025],
        [-0.0005, -0.000625],
        [0.000625, 0.000125],
    ]
)
RETURNS: Final = CONSTANTS + FACTOR_RETURNS @ LOADINGS.T + RESIDUAL_RETURNS


def fitted(returns: NDArray[np.float64] = RETURNS) -> FactorModelFit:
    fit = fit_factor_model(returns, FACTOR_RETURNS, decay_weights(AGES, 2), min_observations=5)
    assert fit is not None
    return fit


def test_the_returns_of_a_fit_come_from_a_snapshot_through_public_functions(tmp_path: Path) -> None:
    # The total-return index of AAA: 10, then 12 + 0.5 cash; of BBB: 20, then 10.
    aaa, bbb = Instrument("AAA"), Instrument("BBB")
    s1, s2 = Session(date(2026, 3, 2)), Session(date(2026, 3, 3))
    closes = {(aaa, s1): 10.0, (aaa, s2): 12.0, (bbb, s1): 20.0, (bbb, s2): 10.0}
    bars = [Bar(i, s, close, close, close, close, 100.0) for (i, s), close in closes.items()]
    store = tmp_path / "snapshots"
    snapshot = read_snapshot(
        store, build_snapshot(store, (s1, s2), bars, dividends=[Dividend(aaa, s2, 0.5)])
    )
    market_data = load_market_data(snapshot, (aaa, bbb), history_start=s1, period_end=s2)
    index = total_return_index(data_view(market_data, s2), (aaa, bbb))
    returns, ends = log_returns(index, np.array([True, True]))
    assert returns == pytest.approx(np.log([[1.25, 0.5]]), rel=REL)
    assert ends.tolist() == [1]


def test_the_fit_holds_the_designed_model_per_instrument() -> None:
    fit = fitted()
    assert fit.weights.tolist() == WEIGHTS
    assert fit.constants == pytest.approx(CONSTANTS, rel=REL)
    assert fit.loadings == pytest.approx(LOADINGS, rel=REL)
    assert fit.residual_returns == pytest.approx(RESIDUAL_RETURNS, rel=REL)


def test_the_fit_refuses_a_single_weight_for_all_returns() -> None:
    # Not the one weight broadcast to every return, which would fit without weights.
    with pytest.raises(ValueError, match="one value per return"):
        fit_factor_model(RETURNS, FACTOR_RETURNS, equal_weights(1), min_observations=5)


def ols_fit() -> FactorModelFit:
    fit = fit_factor_model(RETURNS, FACTOR_RETURNS, equal_weights(5), min_observations=5)
    assert fit is not None
    return fit


def test_the_decay_weights_are_the_halved_powers_of_the_ages() -> None:
    # Ages 10, 8, 4, 2, 0 at half-life 2 give exactly 1/32, 1/16, 1/4, 1/2, 1, and a ratio
    # of age to half-life that is not an integer gives its power of 2 (age 3: 2^-1.5).
    assert decay_weights(AGES, 2).tolist() == WEIGHTS
    assert decay_weights(np.array([3]), 2).tolist() == [2**-1.5]
    # Ages 0 give the weight 1 exactly, as `equal_weights`.
    assert np.array_equal(decay_weights(AGES * 0, 2), equal_weights(5))


def test_the_equal_weights_are_one_per_return() -> None:
    assert equal_weights(5).tolist() == [1.0] * 5
    assert equal_weights(5).dtype == np.float64
    assert len(equal_weights(0)) == 0


def test_the_equal_weight_fit_is_the_unit_weight_regression() -> None:
    # #286, #289. The fit with `equal_weights`, against the independent least squares of
    # [1, factors] on the raw returns.
    ols = ols_fit()
    design = np.column_stack([np.ones(5), FACTOR_RETURNS])
    coefficients = np.linalg.lstsq(design, RETURNS, rcond=None)[0]
    assert np.array_equal(ols.constants, coefficients[0])
    assert np.array_equal(ols.loadings, coefficients[1:].T)
    assert ols.weights.tolist() == [1.0] * 5
    assert ols.effective_sample_size == 5.0
    residuals = RETURNS - design @ coefficients
    centred = RETURNS - RETURNS.mean(axis=0)
    expected = 1 - (residuals**2).sum(axis=0) / (centred**2).sum(axis=0)
    assert ols.r_squared == pytest.approx(expected, rel=REL)


def test_a_long_half_life_approaches_ols() -> None:
    ols, near = (
        ols_fit(),
        fit_factor_model(RETURNS, FACTOR_RETURNS, decay_weights(AGES, 10**12), min_observations=5),
    )
    assert near is not None
    assert near.constants == pytest.approx(ols.constants, rel=REL)
    assert near.loadings == pytest.approx(ols.loadings, rel=REL)
    for name in (*DIAGNOSTICS, "effective_sample_size"):
        assert getattr(near, name) == pytest.approx(getattr(ols, name), rel=REL), name
    # Not vacuous: a short half-life moves the loadings.
    assert not np.allclose(fitted().loadings, ols.loadings, rtol=1e-3)


def test_an_invalid_ols_fit_is_none() -> None:
    assert fit_factor_model(RETURNS, FACTOR_RETURNS, equal_weights(5), min_observations=6) is None
    # A factor with constant returns: the rank is 2, below 1 + 2.
    constant = FACTOR_RETURNS.copy()
    constant[:, 1] = 0.01
    assert fit_factor_model(RETURNS, constant, equal_weights(5), min_observations=5) is None


def test_residual_returns_apply_the_model_to_other_returns() -> None:
    # Out of sample: 0.03 - 0.001 - 1.2·0.01 - 0.5·0.02 = 0.007 and
    # -0.01 + 0.002 - 0.8·0.01 + 0.3·0.02 = -0.01.
    fit = fitted()
    later = residual_returns(
        np.array([[0.03, -0.01]]), np.array([[0.01, 0.02]]), fit.constants, fit.loadings
    )
    assert later == pytest.approx(np.array([[0.007, -0.01]]), rel=REL)


def test_residual_returns_refuse_a_model_of_another_number_of_instruments() -> None:
    # Not the first instrument's model applied to the second one's returns.
    fit = fitted()
    with pytest.raises(ValueError, match="zip"):
        residual_returns(RETURNS[:, [1]], FACTOR_RETURNS, fit.constants, fit.loadings)


def test_residual_returns_are_bit_identical_per_instrument() -> None:
    # One matrix product for all instruments rounds differently, which would change the
    # fingerprints of stored runs (#280).
    rng = np.random.default_rng(0)
    factor_returns, returns = rng.normal(0, 0.01, (252, 2)), rng.normal(0, 0.01, (252, 2))
    both = residual_returns(returns, factor_returns, CONSTANTS, LOADINGS)
    for k in range(2):
        alone = residual_returns(returns[:, [k]], factor_returns, CONSTANTS[[k]], LOADINGS[[k]])
        assert np.array_equal(both[:, [k]], alone)


def test_the_effective_sample_size_is_kishs() -> None:
    # Σw = 59/32 and Σw² = 1349/1024, so n_eff = 59² / 1349. Not n = 5 or Σw = 1.84.
    assert fitted().effective_sample_size == pytest.approx(3481 / 1349, rel=REL)


# Per diagnostic the values of the two instruments.
DIAGNOSTICS: Final = {
    # Not unweighted (0.993), about the unweighted mean (0.99830), uncentred (0.99826) or
    # adjusted (0.996).
    "r_squared": [0.998246675783135, 0.9870921710959287],
    # Not unweighted (0.0037), without the factor n/(n - 3) (0.0010), or Σwe²/(n - 3), which
    # changes with the scale of the weights (0.0010).
    "residual_standard_deviation": [0.0016338578657348775, 0.001611005581322066],
    # Not classical (0.00128, 0.120, 0.143), HC0 (0.00085, 0.084, 0.099), unweighted (0.0015,
    # 0.161, 0.184) or with the weights once instead of squared (0.0067, 0.667, 0.797).
    "constant_standard_errors": [0.0013388978318132647, 0.0011824445521343152],
    "loading_standard_errors": [
        [0.13250456371539157, 0.15724714216758126],
        [0.08805028750274134, 0.12078897160481428],
    ],
    # Not weighted (0.003) or bias-corrected (0.874).
    "residual_return_skewness": [0.5864698930886527, 1.1470759151845915],
    # Not weighted (3.59), bias-corrected (1.28) or without the -3 (2.32).
    "residual_return_excess_kurtosis": [-0.6800720320440901, -0.12129954984148661],
    # Not weighted (0.095), at lag 2 (-0.159) or without the mean (-0.292).
    "residual_return_autocorrelation": [-0.29620863970588235, -0.4649461893257193],
    # Not weighted (0.743), at lag 2 (-0.208), without the mean (0.467), of the absolute
    # values (0.443) or of the squared deviations from the mean (0.358).
    "squared_residual_return_autocorrelation": [0.3658856218108963, -0.177886678085218],
}


@pytest.mark.parametrize("name", list(DIAGNOSTICS))
def test_a_diagnostic_has_its_hand_derived_value_per_instrument(name: str) -> None:
    assert getattr(fitted(), name) == pytest.approx(np.array(DIAGNOSTICS[name]), rel=REL)


def test_the_result_is_a_read_only_copy() -> None:
    returns = RETURNS.copy()
    fit = fitted(returns)
    before = fit.r_squared
    returns[0] = 0.0
    assert fit.r_squared.tolist() == before.tolist()
    for name in (
        "returns",
        "factor_returns",
        "weights",
        "constants",
        "loadings",
        "residual_returns",
    ):
        with pytest.raises(ValueError, match="read-only"):
            getattr(fit, name)[0] = 0.0


# #289. The designed case with the weight of the interior return 2 set to 0: the values of an
# independent script in numpy (normal equations, no windtunnel import; in PR #290) on the
# other four returns. Per diagnostic the values of the two instruments.
ZERO_WEIGHTS: Final = np.array([1 / 32, 1 / 16, 0.0, 1 / 2, 1.0])
ZERO_WEIGHT_VALUES: Final = {
    # Not over all five returns: standard deviation 0.0013132 against 0.0010382 (n = 5 instead
    # of 4 in n / (n - 1 - m)), constant standard error 0.0010081 against 0.0007970.
    "constants": [0.0017373366013071882, -0.0018525326797385676],
    "loadings": [
        [1.2816993464052286, 0.48876633986928136],
        [0.8163398692810452, -0.30224673202614316],
    ],
    "effective_sample_size": 2.024124513618677,
    "r_squared": [0.9984724217405628, 0.9676112246048509],
    "residual_standard_deviation": [0.0013131888475685608, 0.0021622333610827158],
    "constant_standard_errors": [0.0010080715549297215, 0.0016598419568239291],
    # Not over all five residual returns (-0.302), or with the excluded residual set to 0
    # or its pairs masked instead of the neighbours joined (-0.473, -0.428 of the lag-1).
    "residual_return_skewness": [-0.7428968, 0.7428968],
    "residual_return_excess_kurtosis": [-0.88428406, -0.88428406],
    "residual_return_autocorrelation": [-0.57173651, -0.57173651],
    "squared_residual_return_autocorrelation": [-0.23664324, -0.23664324],
}


def zero_weight_fit() -> FactorModelFit:
    fit = fit_factor_model(RETURNS, FACTOR_RETURNS, ZERO_WEIGHTS, min_observations=4)
    assert fit is not None
    return fit


@pytest.mark.parametrize("name", list(ZERO_WEIGHT_VALUES))
def test_a_return_with_weight_0_is_left_out_of_every_diagnostic(name: str) -> None:
    assert getattr(zero_weight_fit(), name) == pytest.approx(
        np.array(ZERO_WEIGHT_VALUES[name]), rel=1e-7
    )


def test_the_residual_return_of_a_return_with_weight_0_is_kept() -> None:
    # The strategy cumulates every row: the excluded return's residual is its value minus the
    # constant and the loadings times its factor returns.
    residuals = zero_weight_fit().residual_returns
    assert residuals.shape == (5, 2)
    assert residuals[2] == pytest.approx([-0.0041013071895424835, -0.0008202614379084899], rel=1e-7)
    fit = zero_weight_fit()
    expected = RETURNS - fit.constants - FACTOR_RETURNS @ fit.loadings.T
    assert residuals == pytest.approx(expected, rel=REL)


def test_a_weight_of_0_equals_dropping_the_return() -> None:
    rng = np.random.default_rng(0)
    factors, returns = rng.normal(0, 0.01, (12, 2)), rng.normal(0, 0.01, (12, 2))
    weights = decay_weights(np.arange(12)[::-1], 3)
    zeroed = weights.copy()
    # The edge return 0 and the adjacent interior returns 5 and 6.
    excluded = [0, 5, 6]
    zeroed[excluded] = 0.0
    kept = np.setdiff1d(np.arange(12), excluded)
    with_zeros = fit_factor_model(returns, factors, zeroed, min_observations=9)
    dropped = fit_factor_model(returns[kept], factors[kept], weights[kept], min_observations=9)
    assert with_zeros is not None and dropped is not None
    assert with_zeros.constants == pytest.approx(dropped.constants, rel=REL)
    assert with_zeros.loadings == pytest.approx(dropped.loadings, rel=REL)
    assert with_zeros.residual_returns[kept] == pytest.approx(dropped.residual_returns, rel=REL)
    for name in (*DIAGNOSTICS, "effective_sample_size"):
        assert getattr(with_zeros, name) == pytest.approx(getattr(dropped, name), rel=REL), name
    # Positive control: with weight 1 instead of 0 on return 5 the fit is another one.
    restored = zeroed.copy()
    restored[5] = weights[5]
    other = fit_factor_model(returns, factors, restored, min_observations=9)
    assert other is not None
    assert not np.allclose(other.constants, dropped.constants, rtol=1e-3)


def test_min_observations_counts_the_returns_with_a_positive_weight() -> None:
    weights = np.array([0.0, 1.0, 1.0, 1.0, 1.0, 1.0])
    returns = np.vstack([RETURNS, RETURNS[:1]])
    factors = np.vstack([FACTOR_RETURNS, FACTOR_RETURNS[:1]])
    assert fit_factor_model(returns, factors, weights, min_observations=6) is None
    assert fit_factor_model(returns, factors, weights, min_observations=5) is not None


def test_a_fit_without_a_positive_weight_or_without_returns_is_none() -> None:
    assert fit_factor_model(RETURNS, FACTOR_RETURNS, np.zeros(5), min_observations=0) is None
    # A refit window with 0 or 1 valid sessions has no return.
    assert (
        fit_factor_model(RETURNS[:0], FACTOR_RETURNS[:0], np.zeros(0), min_observations=0) is None
    )


def test_weights_that_remove_the_rank_give_no_fit() -> None:
    # Two positive weights: the rank is 2, below 1 + 2.
    weights = np.array([0.0, 0.0, 0.0, 1.0, 1.0])
    assert fit_factor_model(RETURNS, FACTOR_RETURNS, weights, min_observations=0) is None
    # A factor that varies only in an excluded return: the design has rank 3, the weighted one 2.
    factors = FACTOR_RETURNS.copy()
    factors[:, 1] = 0.01
    factors[0, 1] = 0.05
    assert fit_factor_model(RETURNS, factors, equal_weights(5), min_observations=0) is not None
    weights = np.array([0.0, 1.0, 1.0, 1.0, 1.0])
    assert fit_factor_model(RETURNS, factors, weights, min_observations=0) is None


@pytest.mark.parametrize(
    ("weights", "message"),
    [
        (np.array([1.0, 1.0, 1.0, 1.0, -1e-12]), "weights must be >= 0"),
        (np.array([np.nan, 1.0, 1.0, 1.0, 1.0]), "weights must be finite"),
        (np.array([1.0, 1.0, 1.0, 1.0, np.nan]), "weights must be finite"),
        (np.array([1.0, 1.0, 1.0, 1.0, np.inf]), "weights must be finite"),
        (np.array([1.0, 1.0, 1.0, 1.0, -np.inf]), "weights must be finite"),
        (np.ones(6), "weights must hold one value per return"),
        (np.ones((5, 1)), "weights must hold one value per return"),
    ],
)
def test_the_fit_refuses_weights_that_are_not_one_finite_value_per_return(
    weights: NDArray[np.float64], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        fit_factor_model(RETURNS, FACTOR_RETURNS, weights, min_observations=5)


def test_the_weights_are_checked_before_the_returns_are_counted() -> None:
    # Two weights for one return, with min_observations 5, are a refusal, not a silent None.
    with pytest.raises(ValueError, match="one value per return"):
        fit_factor_model(RETURNS[:1], FACTOR_RETURNS[:1], np.ones(2), min_observations=5)
    with pytest.raises(ValueError, match="finite"):
        fit_factor_model(RETURNS[:2], FACTOR_RETURNS[:2], np.array([1.0, np.nan]), 5)


def test_a_fit_with_as_many_positive_weights_as_coefficients_has_no_degrees_of_freedom() -> None:
    # Three positive weights, two factors: n = 1 + m, a valid fit whose diagnostics divide by
    # zero. A Python int raises; a NumPy integer would give inf and a RuntimeWarning.
    weights = np.array([0.0, 0.0, 1.0, 1.0, 1.0])
    fit = fit_factor_model(RETURNS, FACTOR_RETURNS, weights, min_observations=3)
    assert fit is not None
    with pytest.raises(ZeroDivisionError):
        _ = fit.residual_standard_deviation
