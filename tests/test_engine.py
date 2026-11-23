"""The shared Engine functions (ADR 0001, 0003, 0005).

Data view, fill slot, reference price and mark prices are the public interface every
backend adapter calls (ADR 0008), so they are tested here directly; everything they
feed into is tested through Run.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest

from tests.synthetic_paths import constant, gap
from tests.synthetic_snapshots import build_snapshot
from windtunnel.engine import (
    MarketData,
    data_view,
    ex_session_dividends,
    fill_slot,
    load_market_data,
    mark_prices,
    reference_price,
)
from windtunnel.kernel import FillConvention, FillSlot, Instrument, MarkPrice, PriceField, Session
from windtunnel.snapshot import Bar, Dividend, Split, read_snapshot
from windtunnel.strategy_interface import BarField, DividendEvent, SplitEvent

AAA, BBB, CCC = Instrument("AAA"), Instrument("BBB"), Instrument("CCC")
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


# Corporate-action events and instrument attributes (D3, D4, D8, D9 on #58). The calendar
# is New York 9:30 to 16:00 in March 2026 before DST: open 14:30 UTC, close 21:00 UTC.
def open_utc(session: Session) -> datetime:
    return datetime.combine(session, datetime.min.time(), UTC) + timedelta(hours=14, minutes=30)


@pytest.fixture
def event_data(tmp_path: Path) -> MarketData:
    # Snapshot order is (instrument, ex_session): AAA S4 before BBB S3; the view orders by
    # (ex-session, instrument). AAA S1 and BBB S1 lie before history start S2, CCC is
    # outside the universe.
    bars = tuple(b for i in ("AAA", "BBB", "CCC") for b in constant(i, SESSIONS, 10.0))
    dividends = (
        Dividend(AAA, S1, 0.5),
        Dividend(AAA, S4, 0.11125),
        Dividend(BBB, S3, 0.0729),
        Dividend(CCC, S3, 0.25),
    )
    splits = (Split(AAA, S3, 2.0), Split(BBB, S1, 0.5), Split(CCC, S3, 0.1))
    attributes = {
        AAA: {"currency": "USD", "sector": "X"},
        BBB: {},
        CCC: {"currency": "USD"},
    }
    store = tmp_path / "snapshots"
    snapshot_id = build_snapshot(store, SESSIONS, bars, dividends, splits, attributes)
    snapshot = read_snapshot(store, snapshot_id)
    return load_market_data(snapshot, (AAA, BBB), history_start=S2, period_end=S4)


def test_events_are_those_of_the_universe_since_history_start_available_at_the_cutoff(
    event_data: MarketData,
) -> None:
    # An event is available at its ex-session's open: not at close S2, but at close S3.
    assert data_view(event_data, S2).dividends() == ()
    assert data_view(event_data, S3).dividends() == (DividendEvent(BBB, S3, open_utc(S3), 0.0729),)
    assert data_view(event_data, S4).dividends() == (
        DividendEvent(BBB, S3, open_utc(S3), 0.0729),
        DividendEvent(AAA, S4, open_utc(S4), 0.11125),
    )
    assert data_view(event_data, S2).splits() == ()
    assert data_view(event_data, S4).splits() == (SplitEvent(AAA, S3, open_utc(S3), 2.0),)


def test_an_event_available_at_the_cutoff_close_is_visible_a_later_one_not(
    event_data: MarketData,
) -> None:
    # On the component (D7 on #58): the snapshot writer fixes available_at at the
    # ex-session's open, so only MarketData can hold an instant at a close.
    close_s2 = event_data.closes[event_data.sessions.index(S2)]
    at_close = DividendEvent(AAA, S2, close_s2, 1.0)
    later = DividendEvent(BBB, S2, close_s2 + timedelta(microseconds=1), 1.0)
    split_at_close = SplitEvent(AAA, S2, close_s2, 2.0)
    split_later = SplitEvent(BBB, S2, close_s2 + timedelta(microseconds=1), 2.0)
    market_data = replace(
        event_data, dividends=(at_close, later), splits=(split_at_close, split_later)
    )

    assert close_s2 == datetime(2026, 3, 3, 21, 0, tzinfo=UTC)
    assert data_view(market_data, S2).dividends() == (at_close,)
    assert data_view(market_data, S2).splits() == (split_at_close,)
    assert data_view(market_data, S3).dividends() == (at_close, later)
    assert data_view(market_data, S3).splits() == (split_at_close, split_later)


def test_instrument_attributes_are_read_only_for_the_universe_without_nulls(
    event_data: MarketData,
) -> None:
    # BBB has no attributes; its "sector" and "currency" columns are null (D8 on #58).
    attributes = data_view(event_data, S2).instrument_attributes()
    assert attributes == {AAA: {"currency": "USD", "sector": "X"}, BBB: {}}
    with pytest.raises(TypeError):
        attributes[CCC] = {}  # type: ignore[index]  # the mapping is read-only
    with pytest.raises(TypeError):
        attributes[AAA]["sector"] = "Y"  # type: ignore[index]  # read-only per instrument


def test_ex_session_dividends_are_those_of_the_cutoff_session_at_scale_6(
    event_data: MarketData,
) -> None:
    assert ex_session_dividends(data_view(event_data, S2)) == {}
    assert ex_session_dividends(data_view(event_data, S3)) == {BBB: Decimal("0.072900")}
    assert ex_session_dividends(data_view(event_data, S4)) == {AAA: Decimal("0.111250")}
