"""A real yfinance response still has the structure of the test fixture (#68).

Downloads one real response, so it is marked `yfinance_live` and skipped unless pytest
runs with `--yfinance-live`; CI never runs it. The response is compared and discarded,
never stored.
"""

from __future__ import annotations

import pytest
import yfinance  # type: ignore[import-untyped]  # no stubs or py.typed

from tests import yfinance_responses as yr

# A liquid XNYS stock with a dividend and a split in 2024 (10-for-1 on 2024-06-10).
TICKER = "NVDA"


@pytest.mark.yfinance_live
def test_a_real_response_has_the_structure_of_the_fixture() -> None:
    real = yfinance.Ticker(TICKER).history(
        start="2024-06-03",
        end="2024-06-14",
        interval="1d",
        auto_adjust=False,
        actions=True,
        raise_errors=True,
    )
    fixture = yr.response()

    assert list(real.columns) == list(fixture.columns)
    assert dict(real.dtypes.astype(str)) == dict(fixture.dtypes.astype(str))
    assert str(real.index.dtype) == str(fixture.index.dtype)
    assert real.index.name == fixture.index.name
    assert all(ts == ts.normalize() for ts in real.index)
    assert (real["Stock Splits"] != 0).sum() == 1
    assert (real["Dividends"] != 0).sum() == 1
