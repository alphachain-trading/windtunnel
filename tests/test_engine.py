"""The shared Engine functions (ADR 0001, 0003, 0005).

Data view, fill slot, reference price and mark prices are the public interface every
backend adapter calls (ADR 0008), so they are tested here directly; everything they
feed into is tested through Run.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest

from tests.synthetic_paths import constant, gap
from tests.synthetic_snapshots import build_snapshot
from windtunnel.engine import (
    MarketData,
    data_view,
    fill_slot,
    load_market_data,
    mark_prices,
    reference_price,
)
from windtunnel.kernel import FillConvention, FillSlot, Instrument, MarkPrice, PriceField, Session
from windtunnel.snapshot import Bar, read_snapshot
from windtunnel.strategy_interface import BarField

AAA, BBB = Instrument("AAA"), Instrument("BBB")
S1, S2, S3, S4 = (Session(date(2026, 3, d)) for d in (2, 3, 4, 5))
SESSIONS = (S1, S2, S3, S4)


def bar(instrument: Instrument, session: Session, open_: float, close: float) -> Bar:
    return Bar(instrument, session, open_, max(open_, close), min(open_, close), close, 100.0)


@pytest.fixture
def market_data(tmp_path: Path) -> MarketData:
    bars = (
        bar(AAA, S1, 10.0, 11.0),
        bar(AAA, S2, 12.0, 13.0),
        bar(AAA, S3, 14.0, 15.0),
        bar(AAA, S4, 16.0, 17.0),
        *gap(constant("BBB", SESSIONS, 20.0), [S3]),
    )
    store = tmp_path / "snapshots"
    snapshot = read_snapshot(store, build_snapshot(store, SESSIONS, bars))
    return load_market_data(snapshot, (AAA, BBB), history_start=S2, period_end=S4)


def test_market_data_spans_history_start_to_period_end(market_data: MarketData) -> None:
    assert market_data.sessions == (S2, S3, S4)
    assert market_data.instruments == (AAA, BBB)


def test_data_view_is_cut_off_and_read_only(market_data: MarketData) -> None:
    view = data_view(market_data, S3)
    assert view.sessions == (S2, S3)
    closes = view.bars(BarField.CLOSE)
    np.testing.assert_array_equal(closes, [[13.0, 20.0], [15.0, np.nan]])
    assert not closes.flags.writeable
    with pytest.raises(ValueError, match="read-only"):
        closes[0, 0] = 0.0


def test_data_view_shares_memory_with_the_market_data(market_data: MarketData) -> None:
    closes = data_view(market_data, S4).bars(BarField.CLOSE)
    assert np.shares_memory(closes, market_data.bars[BarField.CLOSE])


def test_a_kept_view_never_shows_later_data(market_data: MarketData) -> None:
    early = data_view(market_data, S2)
    data_view(market_data, S4)
    assert early.sessions == (S2,)
    assert early.bars(BarField.OPEN).shape == (1, 2)


def test_lookback_and_instrument_selection(market_data: MarketData) -> None:
    view = data_view(market_data, S4)
    selected = view.bars(BarField.OPEN, [BBB, AAA], lookback=2)
    np.testing.assert_array_equal(selected, [[np.nan, 14.0], [20.0, 16.0]])
    assert not selected.flags.writeable
    assert view.bars(BarField.OPEN, lookback=0).shape == (0, 2)
    with pytest.raises(KeyError, match="CCC"):
        view.bars(BarField.OPEN, [Instrument("CCC")])


def test_cutoff_must_be_a_session(market_data: MarketData) -> None:
    with pytest.raises(ValueError, match="not a session"):
        data_view(market_data, S1)


@pytest.mark.parametrize(
    ("convention", "expected"),
    [
        (FillConvention(0, PriceField.CLOSE), FillSlot(S3, PriceField.CLOSE)),
        (FillConvention(1, PriceField.OPEN), FillSlot(S4, PriceField.OPEN)),
        (FillConvention(1, PriceField.CLOSE), FillSlot(S4, PriceField.CLOSE)),
    ],
)
def test_fill_slot(convention: FillConvention, expected: FillSlot) -> None:
    assert fill_slot(S3, convention, SESSIONS) == expected


def test_fill_slot_after_the_period_end_is_none() -> None:
    assert fill_slot(S4, FillConvention(1, PriceField.OPEN), SESSIONS) is None


def test_reference_price(market_data: MarketData) -> None:
    view = data_view(market_data, S4)
    assert reference_price(AAA, FillSlot(S4, PriceField.OPEN), view) == Decimal("16.000000")
    assert reference_price(BBB, FillSlot(S3, PriceField.CLOSE), view) is None
    with pytest.raises(ValueError, match="ends before"):
        reference_price(AAA, FillSlot(S4, PriceField.OPEN), data_view(market_data, S3))


def test_mark_prices_fall_back_to_the_last_available_close_and_flag_it_stale(
    market_data: MarketData,
) -> None:
    # BBB has no bar at S3: marked at its S2 close, stale; fresh again at S4.
    assert mark_prices(data_view(market_data, S3)) == {
        AAA: MarkPrice(Decimal("15.000000"), stale=False),
        BBB: MarkPrice(Decimal("20.000000"), stale=True),
    }
    assert mark_prices(data_view(market_data, S4))[BBB] == MarkPrice(Decimal("20.000000"), False)


def test_an_instrument_without_any_close_has_no_mark_price(tmp_path: Path) -> None:
    bars = (*constant("AAA", SESSIONS, 10.0), Bar(BBB, S1, 5.0, None, None, None, None))
    store = tmp_path / "snapshots"
    snapshot = read_snapshot(store, build_snapshot(store, SESSIONS, bars))
    market_data = load_market_data(snapshot, (AAA, BBB), history_start=S1, period_end=S4)
    assert mark_prices(data_view(market_data, S4)) == {AAA: MarkPrice(Decimal("10.000000"), False)}
