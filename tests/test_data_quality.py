"""The data-quality report through the writer and the reader (ADR 0002; #127).

Each test writes a synthetic snapshot and reads its report back. All tickers and values
are invented.
"""

from __future__ import annotations

import json
import stat
from collections.abc import Iterable
from datetime import date, timedelta
from pathlib import Path

import pytest

from tests.synthetic_paths import constant, gap
from tests.synthetic_snapshots import build_snapshot
from tests.test_snapshot import make_request
from windtunnel.kernel import Instrument, Session
from windtunnel.snapshot import (
    Bar,
    Category,
    DataQualityReport,
    InstrumentDataQuality,
    OutlierCategory,
    SnapshotError,
    SnapshotWriteError,
    Split,
    read_snapshot,
    synthetic,
    write_snapshot,
)
from windtunnel.snapshot.manifest import canonical_bytes

AAA = Instrument("AAA")
BBB = Instrument("BBB")
# Ten consecutive days; the calendar of a synthetic snapshot is free.
DAYS = tuple(Session(date(2026, 3, 2) + timedelta(days=n)) for n in range(10))
NONE = Category(0, ())
COLUMNS = ("open", "high", "low", "close", "volume")


@pytest.fixture
def store(tmp_path: Path) -> Path:
    return tmp_path / "snapshots"


def report_of(
    store: Path,
    bars: Iterable[Bar],
    *,
    splits: Iterable[Split] = (),
) -> DataQualityReport:
    snapshot_id = build_snapshot(store, DAYS, bars, splits=splits)
    return read_snapshot(store, snapshot_id).data_quality


def quality_of(store: Path, bars: Iterable[Bar]) -> InstrumentDataQuality:
    return report_of(store, bars).instruments[AAA]


def bar(
    day: int,
    open: float | None = 10.0,
    high: float | None = 10.0,
    low: float | None = 10.0,
    close: float | None = 10.0,
    volume: float | None = 1000.0,
    instrument: Instrument = AAA,
) -> Bar:
    return Bar(instrument, DAYS[day], open, high, low, close, volume)


def closes(*values: float | None, instrument: Instrument = AAA) -> tuple[Bar, ...]:
    """One bar per value from the first day on, every price equal to the value."""
    return tuple(bar(n, v, v, v, v, instrument=instrument) for n, v in enumerate(values))


def found(*days: int) -> Category:
    return Category(len(days), tuple(DAYS[d] for d in days))


def clean(bars: int) -> InstrumentDataQuality:
    return InstrumentDataQuality(
        bars=bars,
        gaps=NONE,
        nulls=dict.fromkeys(COLUMNS, NONE),
        non_positive_price=NONE,
        negative_volume=NONE,
        zero_volume=NONE,
        inconsistent_ohlc=NONE,
        outliers=OutlierCategory(0, (), returns=bars - 1, min=None, max=None),
    )


def test_a_clean_snapshot_reports_zero_in_every_category(store: Path) -> None:
    report = report_of(store, constant("AAA", DAYS, 10.0) + constant("BBB", DAYS, 20.0))
    assert report == DataQualityReport(0.3, {AAA: clean(10), BBB: clean(10)})


def test_the_stored_file_is_canonical_json_of_the_fixed_shape(store: Path) -> None:
    bars = (
        *constant("AAA", DAYS[:4], 10.0),
        bar(0, 20.0, 20.0, 20.0, 20.0, instrument=BBB),
        bar(2, 10.0, 10.0, 10.0, 10.0, instrument=BBB),
        bar(3, 10.0, 10.0, 10.0, 10.0, None, instrument=BBB),
    )
    snapshot_id = build_snapshot(store, DAYS[:4], bars)
    zero = '{"count":0,"example_sessions":[]}'
    expected = (
        '{"instruments":{"AAA":{"bars":4,'
        f'"gaps":{zero},"inconsistent_ohlc":{zero},"negative_volume":{zero},'
        f'"non_positive_price":{zero},"nulls":{{"close":{zero},"high":{zero},"low":{zero},'
        f'"open":{zero},"volume":{zero}}},'
        '"outliers":{"count":0,"example_sessions":[],"max":null,"min":null,"returns":3},'
        f'"zero_volume":{zero}}},'
        '"BBB":{"bars":3,"gaps":{"count":1,"example_sessions":["2026-03-03"]},'
        f'"inconsistent_ohlc":{zero},"negative_volume":{zero},'
        f'"non_positive_price":{zero},"nulls":{{"close":{zero},"high":{zero},"low":{zero},'
        f'"open":{zero},"volume":{{"count":1,"example_sessions":["2026-03-05"]}}}},'
        '"outliers":{"count":1,"example_sessions":["2026-03-04"],"max":-0.5,"min":-0.5,'
        f'"returns":2}},"zero_volume":{zero}}}}},"outlier_threshold":0.3}}'
    )
    assert (store / snapshot_id / "data_quality.json").read_bytes() == expected.encode()


def test_only_inner_absence_is_a_gap(store: Path) -> None:
    # Absent on days 0 and 1 (leading), 4 and 6 (inner), 8 and 9 (trailing).
    bars = gap(constant("AAA", DAYS, 10.0), [DAYS[d] for d in (0, 1, 4, 6, 8, 9)])
    assert quality_of(store, bars).gaps == found(4, 6)


def test_a_bar_of_nulls_is_not_a_gap(store: Path) -> None:
    quality = quality_of(store, (bar(0), bar(1, None, None, None, None, None), bar(2)))
    assert quality.gaps == NONE
    assert quality.bars == 3


def test_nulls_are_counted_per_column(store: Path) -> None:
    # A different number of nulls per column: open 1, high 2, low 3, close 4, volume 5.
    bars = [
        bar(
            day,
            open=None if day <= 0 else 10.0,
            high=None if day <= 1 else 10.0,
            low=None if day <= 2 else 10.0,
            close=None if day <= 3 else 10.0,
            volume=None if day <= 4 else 1000.0,
        )
        for day in range(6)
    ]
    assert quality_of(store, bars).nulls == {
        "open": found(0),
        "high": found(0, 1),
        "low": found(0, 1, 2),
        "close": found(0, 1, 2, 3),
        "volume": found(0, 1, 2, 3, 4),
    }


def test_zero_and_negative_volume(store: Path) -> None:
    volumes = (0.0, 1e-9, -1.0, None, -1e-9)
    quality = quality_of(store, [bar(n, volume=v) for n, v in enumerate(volumes)])
    assert quality.zero_volume == found(0)
    assert quality.negative_volume == found(2, 4)


def test_non_positive_price(store: Path) -> None:
    bars = (
        bar(0, open=0.0),
        bar(1, high=0.0),
        bar(2, low=0.0),
        bar(3, close=0.0),
        bar(4, 1e-9, 1e-9, 1e-9, 1e-9),
        bar(5, None, None, None, None),
        bar(6, open=None, low=-1.0),
    )
    quality = quality_of(store, bars)
    assert quality.non_positive_price == found(0, 1, 2, 3, 6)


def test_a_bar_with_several_non_positive_prices_counts_once(store: Path) -> None:
    assert quality_of(store, (bar(0, 0.0, 0.0, 0.0, 0.0),)).non_positive_price == found(0)


@pytest.mark.parametrize(
    ("inconsistent", "expected"),
    [
        (bar(0, open=12.0, high=11.0, low=9.0, close=10.0), 1),  # high < open
        (bar(0, open=10.0, high=11.0, low=9.0, close=12.0), 1),  # high < close
        (bar(0, open=8.0, high=11.0, low=9.0, close=10.0), 1),  # low > open
        (bar(0, open=10.0, high=11.0, low=9.0, close=8.0), 1),  # low > close
        (bar(0, open=None, high=9.0, low=10.0, close=None), 1),  # low > high
        (bar(0, open=12.0, high=11.0, low=9.0, close=8.0), 1),  # two comparisons, one bar
        # A null operand skips only its own comparisons: high < close, and low > close.
        (bar(0, open=None, high=11.0, low=10.0, close=12.0), 1),
        (bar(0, open=None, high=11.0, low=10.0, close=9.0), 1),
        (bar(0, open=None, high=11.0, low=9.0, close=10.0), 0),
        (bar(0, open=10.0, high=None, low=10.0, close=10.0), 0),
        (bar(0, open=10.0, high=10.0, low=None, close=10.0), 0),
    ],
)
def test_inconsistent_ohlc(store: Path, inconsistent: Bar, expected: int) -> None:
    assert quality_of(store, (inconsistent,)).inconsistent_ohlc.count == expected


def test_outliers_of_both_signs(store: Path) -> None:
    # Returns of about +0.29, -0.29, +0.31 and -0.31.
    values = (100.0, 129.0, 91.59, 119.9829, 82.788201)
    assert quality_of(store, closes(*values)).outliers == OutlierCategory(
        2,
        (DAYS[3], DAYS[4]),
        returns=4,
        min=82.788201 / 119.9829 - 1,
        max=119.9829 / 91.59 - 1,
    )


def test_min_and_max_are_of_the_outliers_only(store: Path) -> None:
    outliers = quality_of(store, closes(100.0, 150.0, 120.0, 240.0)).outliers
    assert outliers == OutlierCategory(2, (DAYS[1], DAYS[3]), returns=3, min=0.5, max=1.0)


def test_a_return_spans_gaps_and_null_closes(store: Path) -> None:
    bars = (bar(0), bar(2, close=None), bar(4, 20.0, 20.0, 20.0, 20.0))
    outliers = quality_of(store, bars).outliers
    assert outliers == OutlierCategory(1, (DAYS[4],), returns=1, min=1.0, max=1.0)


def test_a_non_positive_close_is_an_outlier_but_never_a_previous_close(store: Path) -> None:
    quality = quality_of(store, closes(10.0, 0.0, -10.0, 20.0))
    assert quality.outliers == OutlierCategory(
        3, (DAYS[1], DAYS[2], DAYS[3]), returns=3, min=-2.0, max=1.0
    )
    assert quality.non_positive_price == found(1, 2)


def test_a_jump_on_a_split_ex_session_is_an_outlier(store: Path) -> None:
    # A recorded 2-for-1 split whose prices are not adjusted.
    report = report_of(store, closes(100.0, 50.0, 51.0), splits=(Split(AAA, DAYS[1], 2.0),))
    assert report.instruments[AAA].outliers == OutlierCategory(
        1, (DAYS[1],), returns=2, min=-0.5, max=-0.5
    )


def test_more_than_five_occurrences_give_the_first_five_ascending(store: Path) -> None:
    # Seven zero volumes; the importer hands the bars over in descending order.
    bars = [bar(n, volume=0.0 if n >= 2 else 1000.0) for n in range(9)]
    assert quality_of(store, reversed(bars)).zero_volume == Category(7, DAYS[2:7])


def test_an_unsorted_calendar_gives_ascending_gaps(store: Path) -> None:
    store.mkdir()
    bars = gap(constant("AAA", DAYS, 10.0), [DAYS[3], DAYS[6]])
    request = make_request(
        instruments=("AAA",),
        period=(DAYS[0], DAYS[-1]),
        sessions=DAYS[::-1],
        bars=bars,
        attributes={"AAA": {}},
    )
    snapshot = read_snapshot(store, write_snapshot(store, request, synthetic.generate(request)))
    assert snapshot.data_quality.instruments[AAA].gaps == found(3, 6)


def test_an_overflowing_outlier_return_is_refused(store: Path) -> None:
    with pytest.raises(SnapshotWriteError, match="data-quality report is not canonical JSON"):
        build_snapshot(store, DAYS, closes(5e-324, 1.0))
    assert list(store.iterdir()) == []


def test_a_tampered_report_fails_the_hash_check(store: Path) -> None:
    snapshot_id = build_snapshot(store, DAYS, constant("AAA", DAYS, 10.0))
    path = store / snapshot_id / "data_quality.json"
    raw = json.loads(path.read_bytes())
    assert read_snapshot(store, snapshot_id).data_quality.instruments[AAA].gaps.count == 0

    # Still a valid report.
    raw["instruments"]["AAA"]["gaps"]["count"] = 1
    path.chmod(path.stat().st_mode | stat.S_IWUSR)
    path.write_bytes(canonical_bytes(raw))

    with pytest.raises(
        SnapshotError, match=r"data_quality\.json does not match its hash in the manifest"
    ):
        read_snapshot(store, snapshot_id)
