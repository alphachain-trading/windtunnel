"""The multi-sector run config `demos/sectors_run_config.toml` (#398; D1.5, D3.2 on #390).

The checks need no snapshot: the sessions come from the XNYS calendar, which the snapshot's
calendar equals by construction (`importers/yfinance.py:_calendar`), and the holdings from
`demos/sectors_snapshot.py`. The check against the real snapshot's bars and events is a
manual step of the recorded run (PR of #398).
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date

import exchange_calendars  # type: ignore[import-untyped]  # no stubs or py.typed
import pytest

from tests.test_demos import REPO_ROOT, _load, _tracker_references
from windtunnel.run import load_run_config, run_config_id

CONFIG_PATH = REPO_ROOT / "demos" / "sectors_run_config.toml"
DEMO = _load(REPO_ROOT / "demos" / "sectors_snapshot.py")


@pytest.fixture(scope="module")
def params() -> Mapping[str, object]:
    return dict(load_run_config(CONFIG_PATH).strategies[0].params)


def test_the_sectors_run_config_loads_and_normalizes() -> None:
    """A wrong key, type or structure, or a sector table that breaks the partition (an
    instrument in two sectors, a sector factor that is also a factor), fails loudly."""
    run_config_id(load_run_config(CONFIG_PATH))


def test_the_sectors_run_config_has_the_snapshot_holdings(params: Mapping[str, object]) -> None:
    """The raw parameters name the snapshot demo's holdings: a ticker typo applied
    consistently (`BRK.B` everywhere), a stock moved to another sector or a missing ETF
    still loads and normalizes, so only this comparison catches it."""
    config = load_run_config(CONFIG_PATH)
    sectors = params["sectors"]
    assert isinstance(sectors, tuple)
    assert {s["sector_factor"]: tuple(s["instruments"]) for s in sectors} == DEMO.HOLDINGS
    stocks = tuple(stock for stocks in DEMO.HOLDINGS.values() for stock in stocks)
    selection = params["pair_selection"]
    assert isinstance(selection, Mapping)
    assert tuple(selection["eligible"]) == stocks
    factor_model = params["factor_model"]
    assert isinstance(factor_model, Mapping)
    assert tuple(factor_model["factors"]) == ("SPY",)
    universe = [str(instrument) for instrument in config.instruments]
    assert len(universe) == len(set(universe))
    assert sorted(universe) == sorted(str(instrument) for instrument in DEMO.INSTRUMENTS)


def test_each_first_and_last_session_is_a_session_of_the_snapshot_period(
    params: Mapping[str, object],
) -> None:
    """Every first and last session is an XNYS session inside the snapshot request's period,
    and every first session lies after the period's first session (a window that starts at
    or before it has no effect). The calendar spans the period plus 31 days at both ends,
    as `_calendar` does.

    A day-off typo that is still a session passes here and is caught by the pinned values of
    the next test. A first session at or before a late instrument's first bar (GEV before
    2024-03-27, for example) also has no effect and passes here: only a check against the
    snapshot's bars catches it, which the recorded run does."""
    request = DEMO.snapshot_request()
    calendar = exchange_calendars.get_calendar(
        request.exchange,
        start=date.fromordinal(request.period_start.toordinal() - 31),
        end=date.fromordinal(request.period_end.toordinal() + 31),
    )
    windows = params["eligibility_windows"]
    assert isinstance(windows, Mapping)
    for kind in ("first_sessions", "last_sessions"):
        for instrument, session in windows[kind].items():
            assert request.period_start <= session <= request.period_end, (kind, instrument)
            assert calendar.is_session(session), (kind, instrument, session)
    for instrument, session in windows["first_sessions"].items():
        assert session > request.period_start, instrument


def test_the_eligibility_windows_are_the_decided_ones(params: Mapping[str, object]) -> None:
    """The first sessions are the first sessions on the instruments' own history: TMUS after
    MetroPCS's history, LIN after Praxair's and MDLZ after the unadjusted spin-off of Kraft
    Foods Group. CTVA and HON have no last session: the filings agree with the data."""
    windows = params["eligibility_windows"]
    assert isinstance(windows, Mapping)
    assert dict(windows["first_sessions"]) == {
        "TMUS": date(2013, 5, 1),
        "LIN": date(2018, 10, 31),
        "MDLZ": date(2012, 10, 2),
    }
    assert dict(windows["last_sessions"]) == {}


def test_the_period_ends_before_the_hold_out() -> None:
    """The sessions from 2022-01-01 on stay untouched until the final check of each
    question (`research/README.md`, Protocol 2)."""
    assert load_run_config(CONFIG_PATH).period_end < date(2022, 1, 1)


def test_the_sectors_run_config_refers_to_no_tracker_item() -> None:
    """Rule 18 of CODING_STANDARDS.md for the file; the positive control is
    `test_the_tracker_reference_check_finds_each_kind`."""
    assert _tracker_references(CONFIG_PATH.read_text(encoding="utf-8")) == []
