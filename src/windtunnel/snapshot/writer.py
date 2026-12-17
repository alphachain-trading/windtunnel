"""The snapshot writer (ADR 0002, Immutability, Creation).

The writer checks only structure and single values, computes the data-quality report,
serializes the report and every table in memory, computes the snapshot ID from the
canonical manifest and refuses an existing ID, all before it touches the snapshot store.
It then builds the snapshot in `<store>/.tmp-<creation_nonce>-<pid>/`, makes the tree
read-only and renames it atomically to `<store>/<snapshot-id>/`. On any error after the
temporary directory exists, the directory is removed.
"""

from __future__ import annotations

import errno
import hashlib
import os
import shutil
import stat
from collections.abc import Sequence
from datetime import UTC, date, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from windtunnel.kernel import canonical_json
from windtunnel.snapshot import schema, synthetic
from windtunnel.snapshot.content import SnapshotContent
from windtunnel.snapshot.data_quality import data_quality_report, report_to_json
from windtunnel.snapshot.errors import (
    SnapshotExistsError,
    SnapshotRequestError,
    SnapshotWriteError,
)
from windtunnel.snapshot.manifest import Manifest, manifest_bytes, snapshot_id_of
from windtunnel.snapshot.request import SnapshotRequest

_MAX_EXAMPLES = 5


def _utc_now() -> datetime:
    return datetime.now(UTC)


def build_snapshot(store: Path, request: SnapshotRequest) -> str:
    """Build the snapshot of a snapshot request into a snapshot store.

    Returns the snapshot ID. Builds only the source `synthetic`; any other source fails
    explicitly (a real source is built by its importer, e.g.
    `windtunnel.importers.yfinance`).
    """
    if request.source != synthetic.SOURCE:
        raise SnapshotRequestError(f"unknown source {request.source!r}")
    return write_snapshot(store, request, synthetic.generate(request))


def write_snapshot(store: Path, request: SnapshotRequest, content: SnapshotContent) -> str:
    """Write a snapshot from an importer's content into a snapshot store.

    Returns the snapshot ID. Raises `SnapshotWriteError` (`SnapshotExistsError` for an
    existing ID) and leaves nothing in the store when a check fails.
    """
    if not store.is_dir():
        raise SnapshotWriteError(f"snapshot store {store} is not a directory")
    _check_structure(request, content)

    tables = {
        name: content.table(name).sort_by([(key, "ascending") for key in schema.SORT_KEYS[name]])
        for name in schema.TABLE_NAMES
    }
    files = {schema.file_name(name): _parquet_bytes(table) for name, table in tables.items()}
    report = data_quality_report(tables["bars"], tables["calendar"])
    try:
        files[schema.DATA_QUALITY_FILE] = canonical_json(report_to_json(report))
    except ValueError as exc:
        raise SnapshotWriteError(f"data-quality report is not canonical JSON: {exc}") from exc

    library_versions = {"pyarrow": pa.__version__, "windtunnel": version("windtunnel")}
    clashes = sorted(set(content.library_versions) & set(library_versions))
    if clashes:
        raise SnapshotWriteError(f"importer library versions clash with the writer's: {clashes}")
    library_versions.update(content.library_versions)

    creation_nonce = uuid4()
    manifest = Manifest(
        snapshot_schema_version=schema.SNAPSHOT_SCHEMA_VERSION,
        source=request.source,
        price_basis=schema.PRICE_BASIS,
        calendar_timezone=content.calendar_timezone,
        snapshot_request=request,
        file_hashes={name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
        importer=content.importer,
        library_versions=library_versions,
        created_at=_utc_now(),
        creation_nonce=creation_nonce,
    )
    try:
        manifest_data = manifest_bytes(manifest)
    except ValueError as exc:
        raise SnapshotWriteError(f"manifest is not canonical JSON: {exc}") from exc
    snapshot_id = snapshot_id_of(manifest_data)
    target = store / snapshot_id
    if target.exists():
        raise SnapshotExistsError(f"snapshot {snapshot_id} already exists in {store}")

    tmp = store / f".tmp-{creation_nonce}-{os.getpid()}"
    try:
        tmp.mkdir()
        for name, data in files.items():
            (tmp / name).write_bytes(data)
        (tmp / schema.MANIFEST_FILE).write_bytes(manifest_data)
        _make_read_only(tmp)
        try:
            tmp.rename(target)
        except OSError as exc:
            if exc.errno in (errno.EEXIST, errno.ENOTEMPTY):
                raise SnapshotExistsError(
                    f"snapshot {snapshot_id} already exists in {store}"
                ) from exc
            raise
    except BaseException:
        _remove_tree(tmp)
        raise
    return snapshot_id


def _parquet_bytes(table: pa.Table) -> bytes:
    sink = pa.BufferOutputStream()
    pq.write_table(table, sink)
    return sink.getvalue().to_pybytes()


def _make_read_only(directory: Path) -> None:
    for path in directory.iterdir():
        path.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    directory.chmod(
        stat.S_IRUSR | stat.S_IXUSR | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH
    )


def _remove_tree(directory: Path) -> None:
    if not directory.exists():
        return
    directory.chmod(stat.S_IRWXU)
    shutil.rmtree(directory)


# --- structural and single-value checks (ADR 0002, Creation) ----------------------------


def _refuse(guard: str, offenders: Sequence[object]) -> SnapshotWriteError:
    shown = ", ".join(repr(o) for o in offenders[:_MAX_EXAMPLES])
    more = f" and {len(offenders) - _MAX_EXAMPLES} more" if len(offenders) > _MAX_EXAMPLES else ""
    return SnapshotWriteError(f"{guard}: {shown}{more}")


def _check_structure(request: SnapshotRequest, content: SnapshotContent) -> None:
    _check_column_types(content)
    _check_calendar_timezone(content.calendar_timezone)
    calendar = content.calendar
    sessions: list[date] = _values(calendar, "session")
    if len(set(sessions)) != len(sessions):
        raise _refuse(
            "calendar sessions are not unique",
            sorted({s for s in sessions if sessions.count(s) > 1}),
        )
    _check_sessions_in_calendar(content, set(sessions))
    _check_non_null(content)
    _check_finite(content)
    _check_positive(content)
    _check_unique_keys(content)
    _check_available_at(content)
    _check_period_covered(request, sessions)
    _check_within_request(request, content)
    _check_requested_instruments(request, content)


def _check_column_types(content: SnapshotContent) -> None:
    expected = {
        "bars": schema.BARS,
        "dividends": schema.DIVIDENDS,
        "splits": schema.SPLITS,
        "calendar": schema.CALENDAR,
    }
    for name, expected_schema in expected.items():
        actual = content.table(name).schema
        if not actual.equals(expected_schema):
            raise SnapshotWriteError(
                f"column types of {name}: expected {_describe(expected_schema)}, "
                f"got {_describe(actual)}"
            )
    actual = content.instruments.schema
    leading = schema.INSTRUMENTS_LEADING
    head = pa.schema(list(actual)[: len(leading)])
    attributes = list(actual)[len(leading) :]
    if not head.equals(leading) or any(
        f.type != schema.INSTRUMENT_ATTRIBUTE_TYPE for f in attributes
    ):
        raise SnapshotWriteError(
            f"column types of instruments: expected {_describe(leading)} followed by "
            f"{schema.INSTRUMENT_ATTRIBUTE_TYPE} attributes, got {_describe(actual)}"
        )


def _describe(s: pa.Schema) -> str:
    return "(" + ", ".join(f"{f.name}: {f.type}" for f in s) + ")"


def _check_calendar_timezone(name: str) -> None:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise SnapshotWriteError(f"calendar_timezone {name!r} is not an IANA time zone") from exc


def _check_sessions_in_calendar(content: SnapshotContent, sessions: set[date]) -> None:
    for name, column in (
        ("bars", "session"),
        ("dividends", "ex_session"),
        ("splits", "ex_session"),
    ):
        table = content.table(name)
        missing = sorted(
            {
                (i, s)
                for i, s in zip(
                    _values(table, "instrument"),
                    _values(table, column),
                    strict=True,
                )
                if s not in sessions
            },
            key=repr,
        )
        if missing:
            raise _refuse(f"{name}: {column} not in the calendar", list(missing))


def _check_non_null(content: SnapshotContent) -> None:
    for name, columns in schema.NON_NULL_COLUMNS.items():
        table = content.table(name)
        for column in columns:
            nulls = table.column(column).null_count
            if nulls:
                raise SnapshotWriteError(f"{name}: column {column} has {nulls} null values")


def _check_finite(content: SnapshotContent) -> None:
    for name in schema.TABLE_NAMES:
        table = content.table(name)
        for column in table.schema:
            if not pa.types.is_floating(column.type):
                continue
            finite = pc.is_finite(table.column(column.name)).to_pylist()
            non_finite = finite.count(False)  # a null is neither
            if non_finite:
                raise SnapshotWriteError(
                    f"{name}: column {column.name} has {non_finite} non-finite values"
                )


def _check_positive(content: SnapshotContent) -> None:
    for name, column in (("dividends", "cash_per_share"), ("splits", "ratio")):
        flags = pc.less_equal(content.table(name).column(column), pa.scalar(0.0)).to_pylist()
        not_positive = flags.count(True)
        if not_positive:
            raise SnapshotWriteError(f"{name}: column {column} has {not_positive} values <= 0")


def _check_unique_keys(content: SnapshotContent) -> None:
    for name, key in schema.SORT_KEYS.items():
        table = content.table(name)
        rows = list(zip(*(_values(table, k) for k in key), strict=True))
        seen: set[tuple[object, ...]] = set()
        duplicates: set[tuple[object, ...]] = set()
        for row in rows:
            (duplicates if row in seen else seen).add(row)
        if duplicates:
            label = ", ".join(key)
            raise _refuse(f"{name}: ({label}) is not unique", sorted(duplicates, key=repr))


def _values(table: pa.Table, column: str) -> list[Any]:
    return table.column(column).to_pylist()


def _instants(table: pa.Table, column: str) -> list[int]:
    # Compared as integer nanoseconds since the epoch, so no precision is lost.
    values: list[int] = table.column(column).cast(pa.int64()).to_pylist()  # type: ignore[assignment]  # nulls refused before
    return values


def _check_available_at(content: SnapshotContent) -> None:
    calendar = content.calendar
    sessions: list[date] = _values(calendar, "session")
    opens = dict(zip(sessions, _instants(calendar, "open"), strict=True))
    closes = dict(zip(sessions, _instants(calendar, "close"), strict=True))
    checks = (
        ("bars", "session", closes, "its session's close"),
        ("dividends", "ex_session", opens, "its ex_session's open"),
        ("splits", "ex_session", opens, "its ex_session's open"),
    )
    for name, column, expected, rule in checks:
        table = content.table(name)
        wrong = [
            (i, s)
            for i, s, at in zip(
                _values(table, "instrument"),
                _values(table, column),
                _instants(table, "available_at"),
                strict=True,
            )
            if at != expected[s]
        ]
        if wrong:
            raise _refuse(f"{name}: available_at is not {rule} in the calendar", wrong)


def _check_period_covered(request: SnapshotRequest, sessions: list[date]) -> None:
    if not sessions or min(sessions) > request.period_start or max(sessions) < request.period_end:
        first = min(sessions) if sessions else None
        last = max(sessions) if sessions else None
        raise SnapshotWriteError(
            f"the calendar ({first} to {last}) does not cover the requested period "
            f"{request.period_start} to {request.period_end}"
        )


def _check_within_request(request: SnapshotRequest, content: SnapshotContent) -> None:
    # The calendar is exempt: it may extend beyond the period, because the period-covered
    # check needs a session at or before period_start.
    requested = set(request.instruments)
    for name in ("bars", "dividends", "splits", "instruments"):
        unrequested = sorted(set(_values(content.table(name), "instrument")) - requested)
        if unrequested:
            raise _refuse(f"{name}: rows for unrequested instruments", unrequested)
    for name, column in (
        ("bars", "session"),
        ("dividends", "ex_session"),
        ("splits", "ex_session"),
    ):
        table = content.table(name)
        outside = sorted(
            {
                (i, s)
                for i, s in zip(_values(table, "instrument"), _values(table, column), strict=True)
                if not request.period_start <= s <= request.period_end
            }
        )
        if outside:
            raise _refuse(f"{name}: {column} outside the requested period", outside)


def _check_requested_instruments(request: SnapshotRequest, content: SnapshotContent) -> None:
    listed = set(_values(content.instruments, "instrument"))
    bars = content.bars
    with_bars = {
        i
        for i, s in zip(
            _values(bars, "instrument"),
            _values(bars, "session"),
            strict=True,
        )
        if request.period_start <= s <= request.period_end
    }
    absent = [i for i in request.instruments if i not in listed]
    if absent:
        raise _refuse("requested instruments missing from the instruments table", list(absent))
    no_bars = [i for i in request.instruments if i not in with_bars]
    if no_bars:
        raise _refuse("requested instruments without a bar in the period", list(no_bars))
