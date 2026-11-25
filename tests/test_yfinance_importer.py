"""The yfinance importer through its entry point `build_yfinance_snapshot` (#68).

`yfinance.Ticker` is replaced by a fake that serves responses from
tests/yfinance_responses.py, so no test touches the network. All tickers and values are
invented; the sessions and their times are real XNYS sessions.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
import yfinance  # type: ignore[import-untyped]  # no stubs or py.typed

from tests import yfinance_responses as yr
from windtunnel.importers import SourceResponseError, build_yfinance_snapshot
from windtunnel.importers import yfinance as importer
from windtunnel.kernel import Instrument, Session
from windtunnel.run import resolve_data_root
from windtunnel.snapshot import (
    CalendarParameters,
    ExplicitParameters,
    Snapshot,
    SnapshotRequest,
    SnapshotRequestError,
    SnapshotWriteError,
    SyntheticParameters,
    YfinanceParameters,
    read_snapshot,
)

LOGGER = "windtunnel.importers.yfinance"
OTHER = "WTFY"


def utc(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


@dataclass
class FakeYahoo:
    """Serves one response per ticker and records every `history` call."""

    responses: Mapping[str, pd.DataFrame]
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    error: Exception | None = None
    # Raised by the next calls of that ticker, one per call, before its response is served.
    failures: dict[str, list[Exception]] = field(default_factory=dict)

    def ticker(self, symbol: str) -> _FakeTicker:
        return _FakeTicker(self, symbol)


@dataclass
class _FakeTicker:
    yahoo: FakeYahoo
    symbol: str

    def history(self, **kwargs: Any) -> pd.DataFrame:
        self.yahoo.calls.append((self.symbol, kwargs))
        if self.yahoo.failures.get(self.symbol):
            raise self.yahoo.failures[self.symbol].pop(0)
        if self.yahoo.error is not None:
            raise self.yahoo.error
        return self.yahoo.responses[self.symbol].copy()


@pytest.fixture
def yahoo(monkeypatch: pytest.MonkeyPatch) -> FakeYahoo:
    fake = FakeYahoo({yr.TICKER: yr.response(), OTHER: yr.response(base=40.0)})
    monkeypatch.setattr(yfinance, "Ticker", fake.ticker)
    return fake


@pytest.fixture(autouse=True)
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The waits between download attempts, recorded instead of slept."""
    recorded: list[float] = []
    monkeypatch.setattr(importer, "_wait", recorded.append)
    return recorded


@pytest.fixture
def store(tmp_path: Path) -> Path:
    path = tmp_path / "snapshots"
    path.mkdir()
    return path


@pytest.fixture
def cache(tmp_path: Path) -> Path:
    return tmp_path / "download_cache"


def make_request(
    instruments: tuple[str, ...] = (yr.TICKER,),
    period: tuple[date, date] = (yr.FIRST, yr.LAST),
    exchange: str = yr.EXCHANGE,
) -> SnapshotRequest:
    return SnapshotRequest(
        instruments=tuple(Instrument(i) for i in instruments),
        period_start=Session(period[0]),
        period_end=Session(period[1]),
        exchange=exchange,
        source_parameters=YfinanceParameters(),
    )


def build(store: Path, cache: Path, request: SnapshotRequest, **kwargs: bool) -> Snapshot:
    return read_snapshot(store, build_yfinance_snapshot(store, cache, request, **kwargs))


def cache_entries(cache: Path) -> list[Path]:
    return sorted(cache.rglob("*.parquet"))


def rows(snapshot: Snapshot, table: str) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = getattr(snapshot, table).to_pylist()
    return result


# --- mapping -----------------------------------------------------------------------------


def test_builds_a_split_adjusted_snapshot_from_one_response_per_instrument(
    store: Path, cache: Path, yahoo: FakeYahoo
) -> None:
    request = make_request()
    before = datetime.now(UTC)
    snapshot = build(store, cache, request)
    after = datetime.now(UTC)

    source = yr.response()
    sessions = yr.sessions()
    bars = rows(snapshot, "bars")
    assert [b["session"] for b in bars] == sessions
    # Close, not Adj Close: split-adjusted, not dividend-adjusted.
    assert [b["close"] for b in bars] == source["Close"].tolist()
    assert [b["open"] for b in bars] == source["Open"].tolist()
    assert [b["high"] for b in bars] == source["High"].tolist()
    assert [b["low"] for b in bars] == source["Low"].tolist()
    assert [b["volume"] for b in bars] == [float(v) for v in source["Volume"]]
    assert {b["instrument"] for b in bars} == {yr.TICKER}

    assert rows(snapshot, "dividends") == [
        {
            "instrument": yr.TICKER,
            "ex_session": yr.DIVIDEND_EX,
            "available_at": utc(2024, 11, 22, 14, 30),
            "cash_per_share": yr.DIVIDEND,
        }
    ]
    assert rows(snapshot, "splits") == [
        {
            "instrument": yr.TICKER,
            "ex_session": yr.SPLIT_EX,
            "available_at": utc(2024, 12, 2, 14, 30),
            "ratio": yr.SPLIT_RATIO,
        }
    ]
    [instrument] = rows(snapshot, "instruments")
    assert instrument["instrument"] == yr.TICKER
    assert before <= instrument["fetched_at"] <= after

    manifest = snapshot.manifest
    assert manifest.source == "yfinance"
    assert manifest.importer == "yfinance"
    assert manifest.price_basis == "split_adjusted"
    assert manifest.calendar_timezone == yr.TIMEZONE
    assert manifest.snapshot_request == request
    assert {"exchange_calendars", "pandas", "yfinance", "pyarrow", "windtunnel"} == set(
        manifest.library_versions
    )

    [(symbol, kwargs)] = yahoo.calls
    assert symbol == yr.TICKER
    assert kwargs == {
        "start": "2024-11-18",
        "end": "2024-12-07",
        "interval": "1d",
        "auto_adjust": False,
        "actions": True,
        "raise_errors": True,
    }


def test_the_calendar_is_frozen_from_exchange_calendars_with_early_closes(
    store: Path, cache: Path, yahoo: FakeYahoo
) -> None:
    snapshot = build(store, cache, make_request())

    calendar = {r["session"]: (r["open"], r["close"]) for r in rows(snapshot, "calendar")}
    assert list(calendar) == yr.sessions()
    assert date(2024, 11, 28) not in calendar  # Thanksgiving
    assert calendar[date(2024, 11, 27)] == (utc(2024, 11, 27, 14, 30), utc(2024, 11, 27, 21))
    assert calendar[date(2024, 11, 29)] == (utc(2024, 11, 29, 14, 30), utc(2024, 11, 29, 18))
    # A bar is available at its session's close, the early close included.
    bars = {b["session"]: b["available_at"] for b in rows(snapshot, "bars")}
    assert bars[date(2024, 11, 29)] == utc(2024, 11, 29, 18)
    assert all(bars[s] == calendar[s][1] for s in bars)


def test_a_period_bounded_by_weekends_gets_a_calendar_covering_it(
    store: Path, cache: Path, yahoo: FakeYahoo
) -> None:
    # Saturday to Sunday: the calendar reaches the sessions before and after.
    snapshot = build(store, cache, make_request(period=(date(2024, 11, 16), date(2024, 12, 8))))

    sessions = [r["session"] for r in rows(snapshot, "calendar")]
    assert sessions[0] == date(2024, 11, 15)
    assert sessions[-1] == date(2024, 12, 9)
    assert [b["session"] for b in rows(snapshot, "bars")] == yr.sessions()


def test_a_missing_price_stays_null(store: Path, cache: Path, yahoo: FakeYahoo) -> None:
    response = yr.response()
    response.loc[response.index[3], "High"] = np.nan
    yahoo.responses = {yr.TICKER: response}

    bars = rows(build(store, cache, make_request()), "bars")

    assert bars[3]["high"] is None
    assert bars[3]["close"] == response["Close"].iloc[3]


def test_a_row_without_any_price_is_no_bar_but_keeps_its_event(
    store: Path, cache: Path, yahoo: FakeYahoo
) -> None:
    response = yr.response()
    ex = response.index[[d.date() == yr.DIVIDEND_EX for d in response.index]]
    response.loc[ex, ["Open", "High", "Low", "Close", "Adj Close"]] = np.nan
    response["Volume"] = response["Volume"].astype("float64")
    response.loc[ex, "Volume"] = np.nan
    yahoo.responses = {yr.TICKER: response}

    snapshot = build(store, cache, make_request())

    assert yr.DIVIDEND_EX not in [b["session"] for b in rows(snapshot, "bars")]
    assert [d["ex_session"] for d in rows(snapshot, "dividends")] == [yr.DIVIDEND_EX]


def test_a_reverse_split_keeps_its_ratio_below_one(
    store: Path, cache: Path, yahoo: FakeYahoo
) -> None:
    response = yr.response()
    response["Stock Splits"] = response["Stock Splits"].where(response["Stock Splits"] == 0, 0.1)
    yahoo.responses = {yr.TICKER: response}

    assert [s["ratio"] for s in rows(build(store, cache, make_request()), "splits")] == [0.1]


# --- consistency with the calendar ------------------------------------------------------


def test_a_source_row_on_a_date_that_is_not_a_session_fails_the_import(
    store: Path, cache: Path, yahoo: FakeYahoo
) -> None:
    thanksgiving = yr.response(dates=[date(2024, 11, 28)])
    response = pd.concat([yr.response(), thanksgiving]).sort_index()
    yahoo.responses = {yr.TICKER: response}

    with pytest.raises(SourceResponseError, match="not sessions of the calendar: 2024-11-28"):
        build_yfinance_snapshot(store, cache, make_request())
    assert list(store.iterdir()) == []


def test_sessions_where_no_instrument_has_a_bar_are_one_warning(
    store: Path, cache: Path, yahoo: FakeYahoo, caplog: pytest.LogCaptureFixture
) -> None:
    gap = {date(2024, 11, 20), date(2024, 11, 21)}
    only_other = date(2024, 11, 25)
    yahoo.responses = {
        yr.TICKER: yr.response(dates=[d for d in yr.sessions() if d not in gap | {only_other}]),
        OTHER: yr.response(base=40.0, dates=[d for d in yr.sessions() if d not in gap]),
    }

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        snapshot = build(store, cache, make_request(instruments=(yr.TICKER, OTHER)))

    warnings = [r for r in caplog.records if r.name == LOGGER]
    assert [r.getMessage() for r in warnings] == [
        "sessions of XNYS without a bar for any instrument: 2024-11-20, 2024-11-21"
    ]
    assert {b["session"] for b in rows(snapshot, "bars")} == set(yr.sessions()) - gap


def test_a_response_in_another_time_zone_fails(store: Path, cache: Path, yahoo: FakeYahoo) -> None:
    response = yr.response().tz_convert("Europe/London")
    yahoo.responses = {yr.TICKER: response}

    with pytest.raises(SourceResponseError, match="time zone Europe/London"):
        build_yfinance_snapshot(store, cache, make_request())


def test_an_intraday_response_fails(store: Path, cache: Path, yahoo: FakeYahoo) -> None:
    response = yr.response()
    response.index = response.index + pd.Timedelta(hours=9, minutes=30)
    yahoo.responses = {yr.TICKER: response}

    with pytest.raises(SourceResponseError, match="is not daily"):
        build_yfinance_snapshot(store, cache, make_request())


# --- responses the importer does not map --------------------------------------------------


def test_a_column_the_importer_does_not_map_fails(
    store: Path, cache: Path, yahoo: FakeYahoo
) -> None:
    response = yr.response()
    response["Repaired?"] = False
    yahoo.responses = {yr.TICKER: response}

    with pytest.raises(SourceResponseError, match=r"does not map: \['Repaired\?'\]"):
        build_yfinance_snapshot(store, cache, make_request())


def test_a_missing_column_fails(store: Path, cache: Path, yahoo: FakeYahoo) -> None:
    yahoo.responses = {yr.TICKER: yr.response().drop(columns=["Stock Splits"])}

    with pytest.raises(SourceResponseError, match=r"lacks the columns \['Stock Splits'\]"):
        build_yfinance_snapshot(store, cache, make_request())


def test_capital_gains_are_accepted_only_when_zero(
    store: Path, cache: Path, yahoo: FakeYahoo
) -> None:
    response = yr.response()
    response["Capital Gains"] = 0.0
    yahoo.responses = {yr.TICKER: response}
    build_yfinance_snapshot(store, cache, make_request())

    response.loc[response.index[2], "Capital Gains"] = 0.5
    with pytest.raises(SourceResponseError, match="capital gains"):
        build_yfinance_snapshot(store, cache, make_request(), refresh=True)


def test_a_yfinance_failure_fails_the_import(
    store: Path, cache: Path, yahoo: FakeYahoo, waits: list[float]
) -> None:
    yahoo.error = RuntimeError("no data found, symbol may be delisted")

    with pytest.raises(SourceResponseError, match="yfinance failed for 'WTFX': no data found"):
        build_yfinance_snapshot(store, cache, make_request())
    assert list(store.iterdir()) == []
    assert len(yahoo.calls) == 1  # not retried
    assert waits == []
    assert cache_entries(cache) == []


# --- the request -------------------------------------------------------------------------


def test_an_unknown_exchange_fails(store: Path, cache: Path, yahoo: FakeYahoo) -> None:
    with pytest.raises(SnapshotRequestError, match="'XNOPE' is not an ISO 10383 MIC"):
        build_yfinance_snapshot(store, cache, make_request(exchange="XNOPE"))
    assert yahoo.calls == []


def test_an_exchange_whose_calendar_has_breaks_fails(
    store: Path, cache: Path, yahoo: FakeYahoo
) -> None:
    # Hong Kong has a lunch break; the snapshot's calendar has only open and close.
    with pytest.raises(SnapshotRequestError, match="XHKG has breaks on 2024-11-18"):
        build_yfinance_snapshot(store, cache, make_request(exchange="XHKG"))
    assert yahoo.calls == []


def test_a_request_of_another_source_fails(store: Path, cache: Path, yahoo: FakeYahoo) -> None:
    request = SnapshotRequest(
        instruments=(Instrument(yr.TICKER),),
        period_start=Session(yr.FIRST),
        period_end=Session(yr.LAST),
        exchange=yr.EXCHANGE,
        source_parameters=SyntheticParameters(
            generator="explicit",
            seed=0,
            generator_parameters=ExplicitParameters(
                calendar=CalendarParameters(
                    sessions=(), open_time=time(9, 30), close_time=time(16), timezone=yr.TIMEZONE
                ),
                bars=(),
                dividends=(),
                splits=(),
                instrument_attributes={},
            ),
        ),
    )
    with pytest.raises(SnapshotRequestError, match="not a yfinance snapshot request"):
        build_yfinance_snapshot(store, cache, request)


def test_a_period_whose_last_session_has_not_closed_fails_before_downloading(
    store: Path, cache: Path, yahoo: FakeYahoo, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The last session closes at 21:00 UTC; a bar fetched before that may be partial.
    monkeypatch.setattr(importer, "_utc_now", lambda: utc(2024, 12, 6, 20, 59))

    with pytest.raises(SnapshotRequestError, match="ends with session 2024-12-06"):
        build_yfinance_snapshot(store, cache, make_request())
    assert yahoo.calls == []


def test_a_response_fetched_before_the_last_close_fails_unless_refreshed(
    store: Path, cache: Path, yahoo: FakeYahoo, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The check before downloading sees the real clock; the fetch is stamped 20:59 UTC,
    # before the last session's close at 21:00 UTC, so the response may hold a partial bar.
    clock = iter([datetime.now(UTC), utc(2024, 12, 6, 20, 59)])
    monkeypatch.setattr(importer, "_utc_now", lambda: next(clock))
    message = "not before the earliest fetched_at .* build with refresh=True"
    with pytest.raises(SnapshotRequestError, match=message):
        build_yfinance_snapshot(store, cache, make_request())
    assert list(store.iterdir()) == []

    # The early response stays in the download cache and is refused again.
    monkeypatch.setattr(importer, "_utc_now", lambda: datetime.now(UTC))
    with pytest.raises(SnapshotRequestError, match=message):
        build_yfinance_snapshot(store, cache, make_request())
    assert list(store.iterdir()) == []
    assert len(yahoo.calls) == 1

    snapshot = build(store, cache, make_request(), refresh=True)
    assert len(yahoo.calls) == 2
    [instrument] = rows(snapshot, "instruments")
    assert instrument["fetched_at"] > utc(2024, 12, 6, 21)


def test_a_requested_instrument_without_a_bar_is_refused_by_the_writer(
    store: Path, cache: Path, yahoo: FakeYahoo
) -> None:
    yahoo.responses = {yr.TICKER: yr.response().iloc[0:0]}

    with pytest.raises(SnapshotWriteError, match="without a bar in the period"):
        build_yfinance_snapshot(store, cache, make_request())


# --- download cache ------------------------------------------------------------------------


def test_the_download_cache_is_reused_unless_refreshed(
    store: Path, cache: Path, yahoo: FakeYahoo
) -> None:
    first = build(store, cache, make_request())
    entry = cache / "yfinance" / yr.TICKER / "2024-11-18_2024-12-06.parquet"
    assert entry.is_file()

    yahoo.error = AssertionError("the cache must serve this import")
    second = build(store, cache, make_request())
    assert len(yahoo.calls) == 1  # only the first import downloaded
    assert rows(second, "instruments") == rows(first, "instruments")
    assert rows(second, "bars") == rows(first, "bars")
    assert second.snapshot_id != first.snapshot_id

    yahoo.error = None
    third = build(store, cache, make_request(), refresh=True)
    assert len(yahoo.calls) == 2
    [old], [new] = rows(first, "instruments"), rows(third, "instruments")
    assert new["fetched_at"] > old["fetched_at"]


def test_an_instrument_is_one_path_segment_in_the_cache(
    store: Path, cache: Path, yahoo: FakeYahoo
) -> None:
    yahoo.responses = {"../X/Y": yr.response()}

    build(store, cache, make_request(instruments=("../X/Y",)))

    [entry] = cache.rglob("*.parquet")
    assert entry.relative_to(cache).parts == (
        "yfinance",
        "..%2FX%2FY",
        "2024-11-18_2024-12-06.parquet",
    )


def test_callers_take_both_paths_from_the_data_root(tmp_path: Path, yahoo: FakeYahoo) -> None:
    data_root = resolve_data_root(tmp_path)
    data_root.snapshot_store.mkdir()

    snapshot_id = build_yfinance_snapshot(
        data_root.snapshot_store, data_root.download_cache, make_request()
    )

    assert (data_root.snapshot_store / snapshot_id).is_dir()
    assert (data_root.download_cache / "yfinance" / yr.TICKER).is_dir()


# --- validation before caching (#128) -------------------------------------------------------


def test_a_malformed_response_leaves_no_cache_entry_and_the_next_import_downloads_again(
    store: Path, cache: Path, yahoo: FakeYahoo, waits: list[float]
) -> None:
    good = yahoo.responses[yr.TICKER]
    yahoo.responses = {yr.TICKER: good.drop(columns=["Stock Splits"])}

    with pytest.raises(SourceResponseError, match="lacks the columns"):
        build_yfinance_snapshot(store, cache, make_request())
    assert len(yahoo.calls) == 1  # a mapping error is not retried
    assert waits == []
    assert cache_entries(cache) == []
    assert list(store.iterdir()) == []

    # The positive control: the next import downloads again instead of reusing the response.
    yahoo.responses = {yr.TICKER: good}
    build(store, cache, make_request())
    assert len(yahoo.calls) == 2
    assert len(cache_entries(cache)) == 1


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("Close", np.inf),
        ("Low", -np.inf),
        ("Volume", np.inf),
        ("Dividends", np.inf),
        ("Stock Splits", np.inf),
    ],
)
def test_a_non_finite_value_is_refused_by_the_mapping_and_not_cached(
    store: Path, cache: Path, yahoo: FakeYahoo, column: str, value: float
) -> None:
    response = yr.response().astype({column: float})  # Volume is integer
    response.loc[response.index[3], column] = value
    yahoo.responses = {yr.TICKER: response}

    # SourceResponseError, not the writer's SnapshotWriteError, and no cache entry: the
    # response was refused before it was cached.
    with pytest.raises(SourceResponseError, match=f"non-finite {column} on 2024-11-21"):
        build_yfinance_snapshot(store, cache, make_request())
    assert cache_entries(cache) == []
    assert list(store.iterdir()) == []


def test_a_duplicate_session_is_refused_by_the_mapping_and_not_cached(
    store: Path, cache: Path, yahoo: FakeYahoo
) -> None:
    response = yr.response()
    yahoo.responses = {yr.TICKER: pd.concat([response, response.iloc[[3]]])}

    with pytest.raises(SourceResponseError, match="several rows for the sessions 2024-11-21"):
        build_yfinance_snapshot(store, cache, make_request())
    assert cache_entries(cache) == []
    assert list(store.iterdir()) == []


# --- retry of transient failures (#128) -----------------------------------------------------


def attempt_warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == LOGGER]


def test_a_transient_failure_followed_by_success_yields_the_snapshot(
    store: Path,
    cache: Path,
    yahoo: FakeYahoo,
    waits: list[float],
    caplog: pytest.LogCaptureFixture,
) -> None:
    yahoo.failures = {yr.TICKER: [OSError("connection reset")]}

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        snapshot = build(store, cache, make_request())

    assert len(yahoo.calls) == 2
    assert waits == [1.0]
    assert attempt_warnings(caplog) == [
        "yfinance download for 'WTFX' failed on attempt 1 of 3: connection reset"
    ]
    assert [b["session"] for b in rows(snapshot, "bars")] == yr.sessions()
    assert len(cache_entries(cache)) == 1


def test_a_persistent_transient_failure_fails_after_the_last_attempt(
    store: Path,
    cache: Path,
    yahoo: FakeYahoo,
    waits: list[float],
    caplog: pytest.LogCaptureFixture,
) -> None:
    errors = [OSError("boom 1"), OSError("boom 2"), OSError("boom 3")]
    yahoo.failures = {yr.TICKER: list(errors)}

    with (
        caplog.at_level(logging.WARNING, logger=LOGGER),
        pytest.raises(SourceResponseError) as raised,
    ):
        build_yfinance_snapshot(store, cache, make_request())

    assert str(raised.value) == "yfinance failed for 'WTFX' after 3 attempts: boom 3"
    assert raised.value.__cause__ is errors[-1]
    assert len(yahoo.calls) == 3
    assert waits == [1.0, 2.0]  # no wait after the last attempt
    assert attempt_warnings(caplog) == [
        "yfinance download for 'WTFX' failed on attempt 1 of 3: boom 1",
        "yfinance download for 'WTFX' failed on attempt 2 of 3: boom 2",
        "yfinance download for 'WTFX' failed on attempt 3 of 3: boom 3",
    ]
    assert cache_entries(cache) == []
    assert list(store.iterdir()) == []


def test_a_rate_limit_fails_at_once_and_a_re_run_resumes_from_the_cache(
    store: Path,
    cache: Path,
    yahoo: FakeYahoo,
    waits: list[float],
    caplog: pytest.LogCaptureFixture,
) -> None:
    limit = yfinance.exceptions.YFRateLimitError()
    yahoo.failures = {OTHER: [limit]}
    request = make_request(instruments=(yr.TICKER, OTHER))

    with (
        caplog.at_level(logging.WARNING, logger=LOGGER),
        pytest.raises(SourceResponseError) as raised,
    ):
        build_yfinance_snapshot(store, cache, request)

    assert str(raised.value) == (
        "yfinance is rate-limiting the download for 'WTFY'; re-run later: "
        "the download cache resumes with the instruments already fetched"
    )
    assert raised.value.__cause__ is limit
    assert [symbol for symbol, _ in yahoo.calls] == [yr.TICKER, OTHER]
    assert waits == []
    assert attempt_warnings(caplog) == []
    assert [p.parent.name for p in cache_entries(cache)] == [yr.TICKER]

    build(store, cache, request)
    assert [symbol for symbol, _ in yahoo.calls] == [yr.TICKER, OTHER, OTHER]
