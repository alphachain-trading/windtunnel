"""Snapshot writer and reader through their entry points (ADR 0002, #52).

All tickers and values are invented; the exchange is the fictitious `SYNTH`.
"""

from __future__ import annotations

import hashlib
import json
import stat
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any
from uuid import UUID

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import pytest

from tests.schema_pins import (
    arrow_columns,
    canonical_digest,
    declared_constants,
    encode_declared,
    pin_message,
)
from tests.synthetic_paths import constant, gap
from windtunnel.kernel import Instrument, Session
from windtunnel.snapshot import (
    Bar,
    CalendarParameters,
    Dividend,
    ExplicitParameters,
    SnapshotContent,
    SnapshotError,
    SnapshotExistsError,
    SnapshotNotFoundError,
    SnapshotRequest,
    SnapshotRequestError,
    SnapshotWriteError,
    Split,
    SyntheticParameters,
    YfinanceParameters,
    build_snapshot,
    find_snapshot,
    read_snapshot,
    schema,
    synthetic,
    write_snapshot,
)
from windtunnel.snapshot import writer as snapshot_writer
from windtunnel.snapshot.manifest import canonical_bytes

# Friday before, and Monday to Wednesday after the start of US daylight saving time
# (2026-03-08), so the UTC close moves from 21:00 to 20:00.
FRI = Session(date(2026, 3, 6))
MON = Session(date(2026, 3, 9))
TUE = Session(date(2026, 3, 10))
WED = Session(date(2026, 3, 11))
SESSIONS = (FRI, MON, TUE, WED)
TZ = "America/New_York"


def utc(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def make_request(
    *,
    instruments: tuple[str, ...] = ("AAA", "BBB"),
    period: tuple[date, date] = (FRI, WED),
    sessions: tuple[date, ...] = SESSIONS,
    bars: tuple[Bar, ...] | None = None,
    dividends: tuple[Dividend, ...] = (),
    splits: tuple[Split, ...] = (),
    attributes: dict[str, dict[str, str]] | None = None,
    generator: str = "explicit",
) -> SnapshotRequest:
    if bars is None:
        bars = constant("AAA", SESSIONS, 10.0) + constant("BBB", SESSIONS, 20.0)
    if attributes is None:
        attributes = {"AAA": {"currency": "USD"}, "BBB": {"currency": "USD"}}
    return SnapshotRequest(
        instruments=tuple(Instrument(i) for i in instruments),
        period_start=Session(period[0]),
        period_end=Session(period[1]),
        exchange="SYNTH",
        source_parameters=SyntheticParameters(
            generator=generator,
            seed=0,
            generator_parameters=ExplicitParameters(
                calendar=CalendarParameters(
                    sessions=tuple(Session(d) for d in sessions),
                    open_time=time(9, 30),
                    close_time=time(16, 0),
                    timezone=TZ,
                ),
                bars=bars,
                dividends=dividends,
                splits=splits,
                instrument_attributes={Instrument(k): v for k, v in attributes.items()},
            ),
        ),
    )


def store_entries(store: Path) -> list[str]:
    return sorted(p.name for p in store.iterdir())


@pytest.fixture
def store(tmp_path: Path) -> Path:
    path = tmp_path / "snapshots"
    path.mkdir()
    return path


# --- round trip ------------------------------------------------------------------------


def test_write_read_round_trip_returns_the_written_data(store: Path) -> None:
    bars = constant("BBB", SESSIONS, 20.0) + gap(constant("AAA", SESSIONS, 10.0), [MON])
    request = make_request(
        bars=bars,
        dividends=(Dividend(instrument=Instrument("AAA"), ex_session=TUE, cash_per_share=0.25),),
        splits=(Split(instrument=Instrument("BBB"), ex_session=MON, ratio=2.0),),
        attributes={"BBB": {"currency": "USD"}, "AAA": {"currency": "USD", "name": "Aaa Inc"}},
    )
    before = datetime.now(UTC)

    snapshot_id = build_snapshot(store, request)
    snapshot = read_snapshot(store, snapshot_id)

    assert snapshot.snapshot_id == snapshot_id
    assert store_entries(store) == [snapshot_id]
    manifest = snapshot.manifest
    assert manifest.snapshot_request == request
    assert manifest.source == "synthetic"
    assert manifest.price_basis == "split_adjusted"
    assert manifest.snapshot_schema_version == schema.SNAPSHOT_SCHEMA_VERSION
    assert manifest.calendar_timezone == TZ
    assert manifest.importer == "synthetic.explicit"
    assert set(manifest.library_versions) == {"pyarrow", "windtunnel"}
    assert before <= manifest.created_at <= datetime.now(UTC)
    assert set(manifest.file_hashes) == {
        "bars.parquet",
        "dividends.parquet",
        "splits.parquet",
        "instruments.parquet",
        "calendar.parquet",
        "data_quality.json",
    }

    closes = [utc(2026, 3, 6, 21), utc(2026, 3, 9, 20), utc(2026, 3, 10, 20), utc(2026, 3, 11, 20)]
    opens = [
        utc(2026, 3, 6, 14, 30),
        utc(2026, 3, 9, 13, 30),
        utc(2026, 3, 10, 13, 30),
        utc(2026, 3, 11, 13, 30),
    ]
    assert snapshot.calendar.to_pylist() == [
        {"session": s, "open": o, "close": c}
        for s, o, c in zip(SESSIONS, opens, closes, strict=True)
    ]
    aaa_sessions = [FRI, TUE, WED]
    aaa_closes = [closes[0], closes[2], closes[3]]
    expected_bars = [
        {
            "instrument": "AAA",
            "session": s,
            "available_at": at,
            "open": 10.0,
            "high": 10.0,
            "low": 10.0,
            "close": 10.0,
            "volume": 1000.0,
        }
        for s, at in zip(aaa_sessions, aaa_closes, strict=True)
    ] + [
        {
            "instrument": "BBB",
            "session": s,
            "available_at": at,
            "open": 20.0,
            "high": 20.0,
            "low": 20.0,
            "close": 20.0,
            "volume": 1000.0,
        }
        for s, at in zip(SESSIONS, closes, strict=True)
    ]
    assert snapshot.bars.to_pylist() == expected_bars
    assert snapshot.dividends.to_pylist() == [
        {
            "instrument": "AAA",
            "ex_session": TUE,
            "available_at": opens[2],
            "cash_per_share": 0.25,
        }
    ]
    assert snapshot.splits.to_pylist() == [
        {"instrument": "BBB", "ex_session": MON, "available_at": opens[1], "ratio": 2.0}
    ]
    instruments = snapshot.instruments.to_pylist()
    assert [row["instrument"] for row in instruments] == ["AAA", "BBB"]
    assert [row["currency"] for row in instruments] == ["USD", "USD"]
    assert [row["name"] for row in instruments] == ["Aaa Inc", None]
    assert all(before <= row["fetched_at"] <= manifest.created_at for row in instruments)

    schemas = {
        "bars": snapshot.bars.schema,
        "calendar": snapshot.calendar.schema,
        "instruments": snapshot.instruments.schema,
    }
    assert schemas["bars"].field("session").type == pa.date32()
    assert schemas["bars"].field("available_at").type == pa.timestamp("ns", tz="UTC")
    assert schemas["calendar"].field("close").type == pa.timestamp("ns", tz="UTC")
    assert schemas["instruments"].field("fetched_at").type == pa.timestamp("ns", tz="UTC")


def test_a_missing_field_stays_null(store: Path) -> None:
    bars = (
        Bar(
            instrument=Instrument("AAA"),
            session=FRI,
            open=None,
            high=1.0,
            low=1.0,
            close=1.0,
            volume=None,
        ),
    )
    request = make_request(instruments=("AAA",), bars=bars, attributes={"AAA": {}})

    snapshot = read_snapshot(store, build_snapshot(store, request))

    row = snapshot.bars.to_pylist()[0]
    assert row["open"] is None
    assert row["volume"] is None


def test_identical_builds_get_different_ids(store: Path) -> None:
    request = make_request()

    first = build_snapshot(store, request)
    second = build_snapshot(store, request)

    assert first != second
    assert store_entries(store) == sorted([first, second])


def test_id_is_recomputable_from_the_stored_manifest(store: Path) -> None:
    snapshot_id = build_snapshot(store, make_request())

    data = (store / snapshot_id / "manifest.json").read_bytes()

    assert hashlib.sha256(data).hexdigest() == snapshot_id
    assert canonical_bytes(json.loads(data)) == data
    manifest = read_snapshot(store, snapshot_id).manifest
    assert isinstance(manifest.creation_nonce, UUID)
    for name, digest in manifest.file_hashes.items():
        assert hashlib.sha256((store / snapshot_id / name).read_bytes()).hexdigest() == digest


def test_the_snapshot_tree_is_read_only(store: Path) -> None:
    snapshot_id = build_snapshot(store, make_request())
    directory = store / snapshot_id
    write_bits = stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH

    assert directory.stat().st_mode & write_bits == 0
    paths = list(directory.iterdir())
    assert len(paths) == 7
    for path in paths:
        assert path.is_file()
        assert path.stat().st_mode & write_bits == 0


# --- reader ------------------------------------------------------------------------------


def test_reading_an_unknown_id_fails(store: Path) -> None:
    with pytest.raises(SnapshotNotFoundError):
        read_snapshot(store, "0" * 64)


@pytest.mark.parametrize("snapshot_id", ["", "abc", "../" + "0" * 61, "A" * 64])
def test_reading_a_malformed_id_fails(store: Path, snapshot_id: str) -> None:
    with pytest.raises(ValueError, match="not a snapshot ID"):
        read_snapshot(store, snapshot_id)


# --- unimplemented sources and generators ------------------------------------------------


def test_an_unknown_generator_fails(store: Path) -> None:
    with pytest.raises(SnapshotRequestError, match="unknown synthetic generator 'random_walk'"):
        build_snapshot(store, make_request(generator="random_walk"))
    assert store_entries(store) == []


def test_build_snapshot_refuses_a_source_with_its_own_importer(store: Path) -> None:
    request = replace(make_request(), source_parameters=YfinanceParameters())
    with pytest.raises(SnapshotRequestError, match="unknown source 'yfinance'"):
        build_snapshot(store, request)
    assert store_entries(store) == []


# --- snapshot request as a tagged union over the sources (#68) ---------------------------


def test_the_source_is_the_tag_of_the_parameter_type() -> None:
    assert make_request().source == "synthetic"
    assert replace(make_request(), source_parameters=YfinanceParameters()).source == "yfinance"


def test_untyped_source_parameters_are_refused() -> None:
    with pytest.raises(SnapshotRequestError, match="source_parameters must be one of"):
        replace(make_request(), source_parameters={"generator": "explicit"})  # type: ignore[arg-type]  # the guard under test


def test_a_synthetic_request_keeps_its_flat_manifest_form(store: Path) -> None:
    # The flat form is part of the snapshot schema.
    snapshot_id = build_snapshot(store, make_request())
    raw = json.loads((store / snapshot_id / "manifest.json").read_bytes())
    assert set(raw["snapshot_request"]) == {
        "source",
        "instruments",
        "period_start",
        "period_end",
        "exchange",
        "generator",
        "seed",
        "generator_parameters",
    }
    assert raw["snapshot_request"]["source"] == "synthetic"


def _rewrite_manifest(
    store: Path, snapshot_id: str, change: Callable[[dict[str, Any]], None]
) -> str:
    """Copy a snapshot under the ID of its changed manifest; returns the new ID."""
    source = store / snapshot_id
    raw = json.loads((source / "manifest.json").read_bytes())
    change(raw)
    data = canonical_bytes(raw)
    new_id = hashlib.sha256(data).hexdigest()
    target = store / new_id
    target.mkdir()
    for path in source.iterdir():
        (target / path.name).write_bytes(path.read_bytes())
    (target / "manifest.json").chmod(stat.S_IRUSR | stat.S_IWUSR)
    (target / "manifest.json").write_bytes(data)
    return new_id


def test_a_yfinance_request_round_trips_through_the_manifest(store: Path) -> None:
    snapshot_id = build_snapshot(store, make_request())

    def to_yfinance(raw: dict[str, Any]) -> None:
        request = raw["snapshot_request"]
        for key in ("generator", "seed", "generator_parameters"):
            del request[key]
        request["source"] = "yfinance"
        request["exchange"] = "XNYS"

    new_id = _rewrite_manifest(store, snapshot_id, to_yfinance)
    request = read_snapshot(store, new_id).manifest.snapshot_request
    assert request.source_parameters == YfinanceParameters()
    assert request.exchange == "XNYS"
    assert request.instruments == (Instrument("AAA"), Instrument("BBB"))


def test_reading_a_manifest_with_an_unknown_source_fails(store: Path) -> None:
    snapshot_id = build_snapshot(store, make_request())

    def to_unknown(raw: dict[str, Any]) -> None:
        raw["snapshot_request"]["source"] = "nowhere"

    new_id = _rewrite_manifest(store, snapshot_id, to_unknown)
    with pytest.raises(SnapshotError, match="unknown source 'nowhere'"):
        read_snapshot(store, new_id)


# --- writer guards -----------------------------------------------------------------------


def content_of(request: SnapshotRequest) -> SnapshotContent:
    """The content the synthetic importer produces, to be altered by a guard test."""
    return synthetic.generate(request)


def test_guard_existing_id(store: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request = make_request()
    content = content_of(request)
    nonce = UUID("00000000-0000-4000-8000-000000000000")
    monkeypatch.setattr(snapshot_writer, "uuid4", lambda: nonce)
    monkeypatch.setattr(snapshot_writer, "_utc_now", lambda: utc(2026, 11, 16, 12))
    first = write_snapshot(store, request, content)

    with pytest.raises(SnapshotExistsError, match=first):
        write_snapshot(store, request, content)

    assert store_entries(store) == [first]


def test_guard_unique_instrument_and_session(store: Path) -> None:
    bars = constant("AAA", SESSIONS, 10.0) + constant("AAA", [MON], 11.0)
    request = make_request(instruments=("AAA",), bars=bars, attributes={"AAA": {}})

    with pytest.raises(SnapshotWriteError, match=r"\(instrument, session\) is not unique"):
        build_snapshot(store, request)

    assert store_entries(store) == []


@pytest.mark.parametrize(
    ("table", "events"),
    [
        ("bars", {}),
        (
            "dividends",
            {"dividends": (Dividend(Instrument("AAA"), Session(date(2026, 3, 7)), 0.1),)},
        ),
        ("splits", {"splits": (Split(Instrument("AAA"), Session(date(2026, 3, 7)), 2.0),)}),
    ],
)
def test_guard_sessions_present_in_the_calendar(
    store: Path, table: str, events: dict[str, tuple[Dividend | Split, ...]]
) -> None:
    bars = constant("AAA", SESSIONS, 10.0) + constant("BBB", SESSIONS, 20.0)
    if table == "bars":
        bars += constant("AAA", [date(2026, 3, 7)], 10.0)  # a Saturday
    request = make_request(bars=bars, **events)  # type: ignore[arg-type]  # per-test events

    with pytest.raises(SnapshotWriteError, match=f"{table}: .*session not in the calendar"):
        build_snapshot(store, request)

    assert store_entries(store) == []


def test_guard_calendar_sessions_unique(store: Path) -> None:
    request = make_request(sessions=(*SESSIONS, WED))

    with pytest.raises(SnapshotWriteError, match="calendar sessions are not unique"):
        build_snapshot(store, request)

    assert store_entries(store) == []


def with_bars(content: SnapshotContent, table: pa.Table) -> SnapshotContent:
    return replace(content, bars=table)


def with_dividends(content: SnapshotContent, table: pa.Table) -> SnapshotContent:
    return replace(content, dividends=table)


def with_splits(content: SnapshotContent, table: pa.Table) -> SnapshotContent:
    return replace(content, splits=table)


@pytest.mark.parametrize(
    ("table", "substitute"),
    [("bars", with_bars), ("dividends", with_dividends), ("splits", with_splits)],
)
def test_guard_available_at_consistent_with_the_calendar(
    store: Path, table: str, substitute: Callable[[SnapshotContent, pa.Table], SnapshotContent]
) -> None:
    request = make_request(
        dividends=(Dividend(Instrument("AAA"), TUE, 0.1),),
        splits=(Split(Instrument("BBB"), MON, 2.0),),
    )
    content = content_of(request)
    original = content.table(table)
    index = original.schema.get_field_index("available_at")
    # One nanosecond late.
    nanos = original.column("available_at").cast(pa.int64())
    shifted = pc.add(nanos, 1).cast(pa.timestamp("ns", tz="UTC"))
    altered = substitute(content, original.set_column(index, "available_at", shifted))

    with pytest.raises(SnapshotWriteError, match=f"{table}: available_at is not"):
        write_snapshot(store, request, altered)

    assert store_entries(store) == []


def test_guard_column_types(store: Path) -> None:
    request = make_request()
    content = content_of(request)
    bars = content.bars
    index = bars.schema.get_field_index("volume")
    as_int = bars.set_column(index, "volume", bars.column("volume").cast(pa.int64()))

    with pytest.raises(SnapshotWriteError, match="column types of bars"):
        write_snapshot(store, request, replace(content, bars=as_int))

    assert store_entries(store) == []


def test_guard_column_types_of_instrument_attributes(store: Path) -> None:
    request = make_request()
    content = content_of(request)
    instruments = content.instruments.append_column("lot_size", pa.array([100, 100]))

    with pytest.raises(SnapshotWriteError, match="column types of instruments"):
        write_snapshot(store, request, replace(content, instruments=instruments))

    assert store_entries(store) == []


def test_guard_key_columns_not_null(store: Path) -> None:
    request = make_request()
    content = content_of(request)
    instruments = content.instruments
    index = instruments.schema.get_field_index("fetched_at")
    nulls = pa.nulls(len(instruments), type=pa.timestamp("ns", tz="UTC"))
    altered = replace(content, instruments=instruments.set_column(index, "fetched_at", nulls))

    with pytest.raises(SnapshotWriteError, match="instruments: column fetched_at has 2 null"):
        write_snapshot(store, request, altered)

    assert store_entries(store) == []


@pytest.mark.parametrize(
    ("table", "column", "value", "substitute"),
    [
        ("bars", "close", float("nan"), with_bars),
        ("bars", "volume", float("inf"), with_bars),
        ("bars", "low", float("-inf"), with_bars),
        ("dividends", "cash_per_share", float("nan"), with_dividends),
        ("splits", "ratio", float("inf"), with_splits),
    ],
)
def test_guard_float_columns_finite(
    store: Path,
    table: str,
    column: str,
    value: float,
    substitute: Callable[[SnapshotContent, pa.Table], SnapshotContent],
) -> None:
    request = make_request(
        dividends=(Dividend(Instrument("AAA"), TUE, 0.1),),
        splits=(Split(Instrument("BBB"), MON, 2.0),),
    )
    content = content_of(request)
    original = content.table(table)
    values = [value, *original.column(column).to_pylist()[1:]]
    index = original.schema.get_field_index(column)
    altered = substitute(
        content, original.set_column(index, column, pa.array(values, pa.float64()))
    )

    with pytest.raises(SnapshotWriteError, match=f"{table}: column {column} has 1 non-finite"):
        write_snapshot(store, request, altered)

    assert store_entries(store) == []


def altered_content(
    request: SnapshotRequest,
    table: str,
    values: list[float | None],
    substitute: Callable[[SnapshotContent, pa.Table], SnapshotContent],
    column: str,
) -> SnapshotContent:
    content = content_of(request)
    original = content.table(table)
    rest = original.column(column).to_pylist()[len(values) :]
    index = original.schema.get_field_index(column)
    return substitute(
        content, original.set_column(index, column, pa.array([*values, *rest], pa.float64()))
    )


@pytest.mark.parametrize("value", [0.0, -0.0, -1e-9, -20.0])
@pytest.mark.parametrize(
    ("table", "column", "substitute"),
    [
        ("dividends", "cash_per_share", with_dividends),
        ("splits", "ratio", with_splits),
    ],
)
def test_guard_positive_dividend_and_split(
    store: Path,
    table: str,
    column: str,
    value: float,
    substitute: Callable[[SnapshotContent, pa.Table], SnapshotContent],
) -> None:
    request = make_request(
        dividends=(Dividend(Instrument("AAA"), TUE, 0.1),),
        splits=(Split(Instrument("BBB"), MON, 2.0),),
    )
    altered = altered_content(request, table, [value], substitute, column)

    with pytest.raises(SnapshotWriteError, match=f"{table}: column {column} has 1 values <= 0"):
        write_snapshot(store, request, altered)

    assert store_entries(store) == []


@pytest.mark.parametrize(
    ("kwargs", "table", "column"),
    [
        ({"dividends": (Dividend(Instrument("AAA"), TUE, -20.0),)}, "dividends", "cash_per_share"),
        ({"dividends": (Dividend(Instrument("AAA"), TUE, 0.0),)}, "dividends", "cash_per_share"),
        ({"splits": (Split(Instrument("BBB"), MON, -2.0),)}, "splits", "ratio"),
        ({"splits": (Split(Instrument("BBB"), MON, 0.0),)}, "splits", "ratio"),
    ],
)
def test_guard_positive_through_the_request(
    store: Path, kwargs: dict[str, Any], table: str, column: str
) -> None:
    with pytest.raises(SnapshotWriteError, match=f"{table}: column {column} has 1 values <= 0"):
        build_snapshot(store, make_request(**kwargs))

    assert store_entries(store) == []


@pytest.mark.parametrize(
    ("kwargs", "table", "column"),
    [
        (
            {
                "dividends": (
                    Dividend(Instrument("AAA"), TUE, -1.0),
                    Dividend(Instrument("BBB"), TUE, -1.0),
                )
            },
            "dividends",
            "cash_per_share",
        ),
        (
            {
                "splits": (
                    Split(Instrument("AAA"), MON, 0.0),
                    Split(Instrument("BBB"), MON, 0.0),
                )
            },
            "splits",
            "ratio",
        ),
    ],
)
def test_guard_positive_counts_every_row(
    store: Path, kwargs: dict[str, Any], table: str, column: str
) -> None:
    with pytest.raises(SnapshotWriteError, match=f"{table}: column {column} has 2 values <= 0"):
        build_snapshot(store, make_request(**kwargs))


@pytest.mark.parametrize("value", [5e-324, 1e-9, 0.25])
@pytest.mark.parametrize(
    ("table", "column"), [("dividends", "cash_per_share"), ("splits", "ratio")]
)
def test_smallest_positive_values_are_accepted(
    store: Path, table: str, column: str, value: float
) -> None:
    kwargs: dict[str, Any] = (
        {"dividends": (Dividend(Instrument("AAA"), TUE, value),)}
        if table == "dividends"
        else {"splits": (Split(Instrument("AAA"), MON, value),)}
    )

    snapshot = read_snapshot(store, build_snapshot(store, make_request(**kwargs)))

    assert getattr(snapshot, table).column(column).to_pylist() == [value]


@pytest.mark.parametrize("value", [float("-inf"), float("nan")])
@pytest.mark.parametrize(
    ("table", "column", "substitute"),
    [
        ("dividends", "cash_per_share", with_dividends),
        ("splits", "ratio", with_splits),
    ],
)
def test_guard_non_finite_is_reported_before_sign(
    store: Path,
    table: str,
    column: str,
    value: float,
    substitute: Callable[[SnapshotContent, pa.Table], SnapshotContent],
) -> None:
    request = make_request(
        dividends=(Dividend(Instrument("AAA"), TUE, 0.1),),
        splits=(Split(Instrument("BBB"), MON, 2.0),),
    )
    altered = altered_content(request, table, [value], substitute, column)

    with pytest.raises(SnapshotWriteError, match=f"{table}: column {column} has 1 non-finite"):
        write_snapshot(store, request, altered)


@pytest.mark.parametrize(
    ("table", "column", "substitute"),
    [
        ("dividends", "cash_per_share", with_dividends),
        ("splits", "ratio", with_splits),
    ],
)
def test_guard_null_dividend_cash_and_split_ratio_report_null(
    store: Path,
    table: str,
    column: str,
    substitute: Callable[[SnapshotContent, pa.Table], SnapshotContent],
) -> None:
    request = make_request(
        dividends=(Dividend(Instrument("AAA"), TUE, 0.1),),
        splits=(Split(Instrument("BBB"), MON, 2.0),),
    )
    altered = altered_content(request, table, [None], substitute, column)

    with pytest.raises(SnapshotWriteError, match=f"{table}: column {column} has 1 null values"):
        write_snapshot(store, request, altered)


def test_importer_library_versions_go_into_the_manifest(store: Path) -> None:
    request = make_request()
    content = replace(content_of(request), library_versions={"somelib": "1.2.3"})
    snapshot_id = write_snapshot(store, request, content)
    versions = read_snapshot(store, snapshot_id).manifest.library_versions
    assert dict(versions) == {
        "pyarrow": pa.__version__,
        "windtunnel": versions["windtunnel"],
        "somelib": "1.2.3",
    }


def test_importer_library_versions_may_not_override_the_writers(store: Path) -> None:
    request = make_request()
    content = replace(content_of(request), library_versions={"pyarrow": "0.0"})
    with pytest.raises(SnapshotWriteError, match=r"clash with the writer's: \['pyarrow'\]"):
        write_snapshot(store, request, content)
    assert store_entries(store) == []


def test_guard_calendar_timezone(store: Path) -> None:
    request = make_request()
    content = replace(content_of(request), calendar_timezone="Synth/Nowhere")

    with pytest.raises(SnapshotWriteError, match="not an IANA time zone"):
        write_snapshot(store, request, content)

    assert store_entries(store) == []


def test_guard_requested_instrument_in_the_instruments_table(store: Path) -> None:
    request = make_request(attributes={"AAA": {}})

    with pytest.raises(SnapshotWriteError, match="missing from the instruments table: 'BBB'"):
        build_snapshot(store, request)

    assert store_entries(store) == []


def test_guard_requested_instrument_has_a_bar_in_the_period(store: Path) -> None:
    # BBB is in the instruments table but has no bar.
    request = make_request(bars=constant("AAA", SESSIONS, 10.0))

    with pytest.raises(SnapshotWriteError, match="without a bar in the period: 'BBB'"):
        build_snapshot(store, request)

    assert store_entries(store) == []


@pytest.mark.parametrize(
    ("request_args", "message"),
    [
        (
            {"bars": constant("AAA", SESSIONS, 10.0) + constant("CCC", SESSIONS, 30.0)},
            "bars: rows for unrequested instruments: 'CCC'",
        ),
        (
            {"attributes": {"AAA": {}, "BBB": {}, "CCC": {}}},
            "instruments: rows for unrequested instruments: 'CCC'",
        ),
        (
            {"dividends": (Dividend(Instrument("CCC"), TUE, 0.1),)},
            "dividends: rows for unrequested instruments: 'CCC'",
        ),
        ({"period": (MON, WED)}, "bars: session outside the requested period"),
        (
            {
                "period": (FRI, TUE),
                "bars": constant("AAA", SESSIONS[:3], 10.0) + constant("BBB", SESSIONS[:3], 20.0),
                "splits": (Split(Instrument("AAA"), WED, 2.0),),
            },
            "splits: ex_session outside the requested period",
        ),
    ],
    ids=[
        "unrequested-bars",
        "unrequested-instruments-row",
        "unrequested-dividend",
        "bar-outside-period",
        "split-outside-period",
    ],
)
def test_guard_nothing_beyond_the_request(
    store: Path, request_args: dict[str, object], message: str
) -> None:
    # The calendar (FRI to WED) may extend beyond the period; only data rows are refused.
    request = make_request(**request_args)  # type: ignore[arg-type]  # per-case arguments

    with pytest.raises(SnapshotWriteError, match=message):
        build_snapshot(store, request)

    assert store_entries(store) == []


@pytest.mark.parametrize(
    "period",
    [(date(2026, 3, 5), WED), (FRI, date(2026, 3, 12))],
    ids=["starts-before", "ends-after"],
)
def test_guard_period_covered_by_the_calendar(store: Path, period: tuple[date, date]) -> None:
    request = make_request(period=period)

    with pytest.raises(SnapshotWriteError, match="does not cover the requested period"):
        build_snapshot(store, request)

    assert store_entries(store) == []


def test_a_failure_after_the_temporary_directory_leaves_nothing(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(directory: Path) -> None:
        raise OSError("simulated failure")

    monkeypatch.setattr(snapshot_writer, "_make_read_only", fail)

    with pytest.raises(OSError, match="simulated failure"):
        build_snapshot(store, make_request())

    assert store_entries(store) == []


# --- finding a snapshot by its snapshot request ---------------------------------------


def test_find_snapshot_returns_the_snapshot_built_from_an_equal_request(store: Path) -> None:
    # Dividends, splits and attributes, so the whole request survives the manifest.
    def request() -> SnapshotRequest:
        return make_request(
            dividends=(Dividend(Instrument("AAA"), TUE, 0.25),),
            splits=(Split(Instrument("BBB"), WED, 2.0),),
            attributes={"AAA": {"currency": "USD"}, "BBB": {"currency": "USD", "x": "y"}},
        )

    other = build_snapshot(store, make_request())
    snapshot_id = build_snapshot(store, request())

    assert find_snapshot(store, request()) == snapshot_id
    assert find_snapshot(store, make_request()) == other


def test_find_snapshot_returns_none_without_a_match(store: Path) -> None:
    assert find_snapshot(store, make_request()) is None
    build_snapshot(store, make_request())

    assert find_snapshot(store, make_request(instruments=("AAA",))) is None


def test_find_snapshot_fails_on_more_than_one_match(store: Path) -> None:
    first = build_snapshot(store, make_request())
    second = build_snapshot(store, make_request())

    with pytest.raises(SnapshotError, match="2 snapshots") as excinfo:
        find_snapshot(store, make_request())
    assert first in str(excinfo.value) and second in str(excinfo.value)


@pytest.mark.parametrize("offset", [-1, 1])
def test_find_snapshot_skips_another_schema_version(store: Path, offset: int) -> None:
    # The rest of the other version's manifest cannot be parsed either.
    version = schema.SNAPSHOT_SCHEMA_VERSION + offset
    current = build_snapshot(store, make_request())

    def other_version(raw: dict[str, Any]) -> None:
        raw["snapshot_schema_version"] = version

    def other_version_unparseable(raw: dict[str, Any]) -> None:
        raw["snapshot_schema_version"] = version
        raw["snapshot_request"] = "another form"

    others = [
        _rewrite_manifest(store, current, change)
        for change in (other_version, other_version_unparseable)
    ]

    assert find_snapshot(store, make_request()) == current
    for other in others:
        with pytest.raises(SnapshotError, match=f"unknown snapshot_schema_version {version}"):
            read_snapshot(store, other)


def test_find_snapshot_fails_on_an_invalid_manifest_of_the_current_version(store: Path) -> None:
    snapshot_id = build_snapshot(store, make_request())

    def to_unknown(raw: dict[str, Any]) -> None:
        raw["snapshot_request"]["source"] = "nowhere"

    _rewrite_manifest(store, snapshot_id, to_unknown)
    with pytest.raises(SnapshotError, match="unknown source 'nowhere'"):
        find_snapshot(store, make_request())


def test_find_snapshot_fails_on_a_missing_store(tmp_path: Path) -> None:
    with pytest.raises(SnapshotError, match="not a directory"):
        find_snapshot(tmp_path / "missing", make_request())


# --- snapshot schema pin (ADR 0002, Format and layout; Schema evolution) -------------------


def snapshot_schema_digest() -> str:
    """SHA-256 of the declarative snapshot schema: every public constant of
    `snapshot.schema` except the version itself (D9 on #109)."""
    return canonical_digest(declared_constants(schema, exclude=("SNAPSHOT_SCHEMA_VERSION",)))


def test_a_boolean_constant_has_no_encoding() -> None:
    # The positive control is the pin test, which encodes int and float constants.
    with pytest.raises(TypeError, match="cannot encode bool"):
        encode_declared(True, "constant")


def snapshot_content_digest(directory: Path) -> str:
    """SHA-256 of what a stored snapshot says, independent of the Parquet bytes.

    Each table read back (schema and rows), the data-quality report, the file list,
    and the manifest without its volatile or byte-dependent fields: `creation_nonce`,
    `created_at`, `file_hashes` and the library versions (their names stay).
    """
    manifest = json.loads((directory / schema.MANIFEST_FILE).read_bytes())
    for volatile in ("creation_nonce", "created_at", "file_hashes"):
        del manifest[volatile]
    manifest["library_versions"] = sorted(manifest["library_versions"])
    tables = {}
    for name in schema.TABLE_NAMES:
        table = pq.read_table(directory / schema.file_name(name))
        tables[name] = {"columns": arrow_columns(table.schema), "rows": table.to_pylist()}
    files = sorted(p.name for p in directory.iterdir())
    data_quality = json.loads((directory / schema.DATA_QUALITY_FILE).read_bytes())
    return canonical_digest(
        {
            "manifest": manifest,
            "tables": tables,
            "data_quality": data_quality,
            "files": files,
        }
    )


def test_the_snapshot_schema_is_pinned_to_its_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Every table, a null bar field, two attribute columns; `fetched_at` held fixed.
    monkeypatch.setattr(synthetic, "_utc_now", lambda: utc(2026, 3, 1, 12))
    request = make_request(
        bars=constant("BBB", SESSIONS, 20.0) + gap(constant("AAA", SESSIONS, 10.0), [MON]),
        dividends=(Dividend(instrument=Instrument("AAA"), ex_session=TUE, cash_per_share=0.25),),
        splits=(Split(instrument=Instrument("BBB"), ex_session=MON, ratio=0.5),),
        attributes={"BBB": {"currency": "USD"}, "AAA": {"currency": "USD", "name": "Aaa Inc"}},
    )
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    first_id = build_snapshot(first, request)
    second_id = build_snapshot(second, request)

    reference = snapshot_content_digest(first / first_id)

    # Two writes differ in their IDs (nonce, creation time) but not in the pinned value.
    assert first_id != second_id
    assert snapshot_content_digest(second / second_id) == reference
    assert (schema.SNAPSHOT_SCHEMA_VERSION, snapshot_schema_digest(), reference) == (
        2,
        "afa91097c844df02ce9958ba39c95f672c5c477f2fb98f766cc534026df056b8",
        "c1e542c1d5367e1adbebe0ab0b1f944ca185843ad2d82487dbb3274121e3d2d5",
    ), pin_message("snapshot schema", "SNAPSHOT_SCHEMA_VERSION", "ADR 0002, Schema evolution")
