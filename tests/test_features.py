"""The fit ID of a fit (ADR 0010; glossary: Fit ID): the fit name and the refit session.

The expected values are derived by hand from the ADR's format `<fit name>-<refit session>`
with the session in ISO form, and from the glossary's example `factor_model-2026-03-31`. Fit
IDs are not observable through a run (no trace field carries them yet), so this is a unit
test of the feature module.
"""

from __future__ import annotations

from datetime import date

import pytest

from windtunnel.components.strategy.factor_model import FACTOR_MODEL
from windtunnel.components.strategy.features import Fit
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
