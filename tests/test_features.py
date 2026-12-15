"""The fit ID of a fit (ADR 0010; glossary: Fit ID): the fit name and the refit session; the
Engle-Granger test (#318).

The expected values are derived by hand from the ADR's format `<fit name>-<refit session>`
with the session in ISO form, and from the glossary's example `factor_model-2026-03-31`. Fit
IDs are not observable through a run (no trace field carries them yet), so this is a unit
test of the feature module.
"""

from __future__ import annotations

from datetime import date
from typing import Final

import numpy as np
import pytest
from numpy.typing import NDArray

from windtunnel.components.strategy.factor_model import FACTOR_MODEL
from windtunnel.components.strategy.features import Fit, engle_granger
from windtunnel.components.strategy.pair_signal import HEDGE
from windtunnel.kernel import Session


@pytest.mark.parametrize(
    ("fit_name", "refit_session", "expected"),
    [
        (FACTOR_MODEL, Session(date(2026, 3, 31)), "factor_model-2026-03-31"),
        (HEDGE, Session(date(2026, 4, 7)), "hedge-2026-04-07"),
    ],
)
def test_a_fit_id_is_the_fit_name_and_the_refit_session(
    fit_name: str, refit_session: Session, expected: str
) -> None:
    assert Fit(fit_name, refit_session, parameters=None).fit_id == expected


def test_two_fit_names_on_one_session_give_distinct_fit_ids() -> None:
    session = Session(date(2026, 3, 31))
    factor_model = Fit(FACTOR_MODEL, session, parameters=None)
    hedge = Fit(HEDGE, session, parameters=None)
    assert (factor_model.fit_id, hedge.fit_id) == ("factor_model-2026-03-31", "hedge-2026-03-31")


# --- The Engle-Granger test (#318) ---------------------------------------------------------
#
# The expected values are not statsmodels': they come from an independent numpy implementation
# (OLS with intercept of the first level on the second; the ADF regression without constant on
# the demeaned residuals with `lags` lagged differences; MacKinnon's 1994 coefficients for
# N = 2 with constant, written out with math.erfc; scratch script `eg.py` in the PR of #318). Its
# p-value agrees with the table's critical values of MacKinnon (2010) for N = 2 with constant
# (-3.89644, -3.33613, -3.04445 give 0.010032, 0.049956, 0.100014) and with statsmodels'
# `coint` to 4e-14 over 200 random cases. Each wrong variant named below changes the values.

REL: Final = 1e-12
# Case 1 rejects (small-p branch of the p-value), case 2 does not (large-p branch).
CASE_1: Final = (
    [0.0, 0.3, 0.1, 0.5, 0.4, 0.9, 0.7, 1.0, 1.4, 1.1, 1.6, 1.5],
    [0.0, 0.2, 0.3, 0.4, 0.6, 0.7, 0.9, 1.0, 1.1, 1.3, 1.4, 1.6],
)
CASE_2: Final = (
    [0.0, 0.1, 0.3, 0.6, 0.8, 0.7, 0.9, 1.2, 1.1, 0.9, 0.6, 0.5],
    [0.0, 0.2, 0.1, 0.4, 0.3, 0.2, 0.6, 0.5, 0.4, 0.8, 0.7, 0.6],
)
# (case, lags): (hedge ratio, statistic, p-value)
EXPECTED: Final = {
    (1, 0): (1.0105293945598126, -8.158986044303475, 1.2021704129106939e-11),
    (1, 1): (1.0105293945598126, -3.970992066049339, 0.00789531756817201),
    (2, 0): (0.8970588235294114, -1.5254275829678963, 0.7513130749075532),
    (2, 1): (0.8970588235294114, -2.1198496676304006, 0.4659963567311277),
}


def levels_of(case: int) -> NDArray[np.float64]:
    first, second = CASE_1 if case == 1 else CASE_2
    return np.column_stack([first, second]).astype(np.float64)


@pytest.mark.parametrize(("case", "lags"), sorted(EXPECTED))
def test_engle_granger_gives_the_hedge_ratio_statistic_and_p_value(case: int, lags: int) -> None:
    # Catches regression "c" or autolag in the ADF, another N or regression in the p-value,
    # maxlag off by one, a spread that is not demeaned, the second leg regressed on the first.
    levels = levels_of(case)
    result = engle_granger(levels, np.ones(len(levels), dtype=bool), lags, min_observations=5)
    assert result is not None
    beta, statistic, p_value = EXPECTED[case, lags]
    assert result.observations == 12
    assert result.hedge_ratio == pytest.approx(beta, rel=REL)
    assert result.statistic == pytest.approx(statistic, rel=REL)
    assert result.p_value == pytest.approx(p_value, rel=REL)


def test_engle_granger_skips_an_invalid_session() -> None:
    # A NaN row inside the window, marked invalid, changes nothing: it does not reach the ADF
    # regression and is not counted.
    levels = np.insert(levels_of(1), 5, np.nan, axis=0)
    valid = np.insert(np.ones(12, dtype=bool), 5, False)
    result = engle_granger(levels, valid, 1, min_observations=5)
    assert result is not None
    beta, statistic, p_value = EXPECTED[1, 1]
    assert result.observations == 12
    assert result.hedge_ratio == pytest.approx(beta, rel=REL)
    assert result.statistic == pytest.approx(statistic, rel=REL)
    assert result.p_value == pytest.approx(p_value, rel=REL)


def test_engle_granger_is_none_below_min_observations() -> None:
    # Also with lags for which `adfuller` would raise at that n: the level fit is refused
    # first.
    levels = levels_of(1)[:4]
    assert engle_granger(levels, np.ones(4, dtype=bool), 3, min_observations=5) is None
    valid = np.ones(12, dtype=bool)
    valid[4:] = False
    assert engle_granger(levels_of(1), valid, 3, min_observations=5) is None
