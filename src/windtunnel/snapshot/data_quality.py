"""The data-quality report of a snapshot (ADR 0002, Data-quality report; #127).

The writer computes the report on `bars` and stores it as `data_quality.json`. It only
reports: it never fills, corrects or rejects. The fields of `InstrumentDataQuality` are the
single list of category names: the stored keys and the decoded fields come from them.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, fields, is_dataclass
from datetime import date
from types import MappingProxyType
from typing import Any

import pyarrow as pa

from windtunnel.kernel import Instrument, Session
from windtunnel.snapshot import schema
from windtunnel.snapshot.manifest import JsonValue

type _Row = Mapping[str, Any]

_VALUE_COLUMNS = tuple(c for c in schema.BARS.names if c not in schema.NON_NULL_COLUMNS["bars"])
_PRICE_COLUMNS = tuple(c for c in _VALUE_COLUMNS if c != "volume")

# A bar is inconsistent when the first price of a pair is below the second.
_OHLC_PAIRS = (
    ("high", "open"),
    ("high", "close"),
    ("open", "low"),
    ("close", "low"),
    ("high", "low"),
)


@dataclass(frozen=True)
class Category:
    """The occurrences in one category: their number and the first sessions, ascending."""

    count: int
    example_sessions: tuple[Session, ...]


@dataclass(frozen=True)
class OutlierCategory(Category):
    """The outliers, the number of returns computed, and the signed minimum and maximum of
    the outlier returns (None without outliers)."""

    returns: int
    min: float | None
    max: float | None


@dataclass(frozen=True)
class InstrumentDataQuality:
    """The number of bars of one instrument and every category."""

    bars: int
    gaps: Category
    nulls: Mapping[str, Category]
    non_positive_price: Category
    negative_volume: Category
    zero_volume: Category
    inconsistent_ohlc: Category
    outliers: OutlierCategory

    def __post_init__(self) -> None:
        object.__setattr__(self, "nulls", MappingProxyType(dict(self.nulls)))


@dataclass(frozen=True)
class DataQualityReport:
    """The content of `data_quality.json`."""

    outlier_threshold: float
    instruments: Mapping[Instrument, InstrumentDataQuality]

    def __post_init__(self) -> None:
        object.__setattr__(self, "instruments", MappingProxyType(dict(self.instruments)))


def data_quality_report(bars: pa.Table, calendar: pa.Table) -> DataQualityReport:
    """The report on `bars`; both tables are sorted by their `schema.SORT_KEYS`."""
    sessions: list[Session] = calendar.column("session").to_pylist()  # type: ignore[assignment]  # date32, non-null
    by_instrument: dict[Instrument, list[_Row]] = {}
    for row in bars.to_pylist():
        by_instrument.setdefault(Instrument(row["instrument"]), []).append(row)
    return DataQualityReport(
        outlier_threshold=schema.OUTLIER_RETURN_THRESHOLD,
        instruments={i: _instrument(rows, sessions) for i, rows in by_instrument.items()},
    )


def _instrument(rows: list[_Row], calendar: list[Session]) -> InstrumentDataQuality:
    present = {row["session"] for row in rows}
    first, last = rows[0]["session"], rows[-1]["session"]
    return InstrumentDataQuality(
        bars=len(rows),
        gaps=_category(s for s in calendar if first < s < last and s not in present),
        nulls={
            column: _category(row["session"] for row in rows if row[column] is None)
            for column in _VALUE_COLUMNS
        },
        non_positive_price=_category(
            row["session"]
            for row in rows
            if any(row[column] is not None and row[column] <= 0 for column in _PRICE_COLUMNS)
        ),
        negative_volume=_category(
            row["session"] for row in rows if row["volume"] is not None and row["volume"] < 0
        ),
        zero_volume=_category(row["session"] for row in rows if row["volume"] == 0),
        inconsistent_ohlc=_category(
            row["session"]
            for row in rows
            if any(
                row[a] is not None and row[b] is not None and row[a] < row[b]
                for a, b in _OHLC_PAIRS
            )
        ),
        outliers=_outliers(rows),
    )


def _category(sessions: Iterable[Session]) -> Category:
    found = list(sessions)
    return Category(len(found), tuple(found[: schema.MAX_EXAMPLE_SESSIONS]))


def _outliers(rows: list[_Row]) -> OutlierCategory:
    returns: list[tuple[Session, float]] = []
    previous_close: float | None = None
    for row in rows:
        close = row["close"]
        if close is None:
            continue
        if previous_close is not None:
            returns.append((row["session"], close / previous_close - 1))
        if close > 0:
            previous_close = close
    outliers = [(s, r) for s, r in returns if abs(r) > schema.OUTLIER_RETURN_THRESHOLD]
    category = _category(s for s, _ in outliers)
    return OutlierCategory(
        count=category.count,
        example_sessions=category.example_sessions,
        returns=len(returns),
        min=min((r for _, r in outliers), default=None),
        max=max((r for _, r in outliers), default=None),
    )


# --- JSON --------------------------------------------------------------------------------


def report_to_json(report: DataQualityReport) -> JsonValue:
    """The report as a JSON value, stored in the canonical form."""
    return _to_json(report)


def _to_json(value: Any) -> JsonValue:
    if is_dataclass(value):
        return {f.name: _to_json(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, Mapping):
        return {str(k): _to_json(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return [_to_json(v) for v in value]
    if isinstance(value, date):
        return value.isoformat()
    json_value: JsonValue = value
    return json_value


def report_from_json(raw: Any) -> DataQualityReport:
    """The typed report of the decoded `data_quality.json`."""
    return DataQualityReport(
        outlier_threshold=raw["outlier_threshold"],
        instruments={
            Instrument(i): _instrument_from_json(v) for i, v in raw["instruments"].items()
        },
    )


def _instrument_from_json(raw: Any) -> InstrumentDataQuality:
    values: dict[str, Any] = {
        "bars": raw["bars"],
        "nulls": {column: _category_from_json(v) for column, v in raw["nulls"].items()},
        "outliers": OutlierCategory(
            **{**raw["outliers"], "example_sessions": _sessions(raw["outliers"])}
        ),
    }
    for field in fields(InstrumentDataQuality):
        if field.name not in values:
            values[field.name] = _category_from_json(raw[field.name])
    return InstrumentDataQuality(**values)


def _category_from_json(raw: Any) -> Category:
    return Category(count=raw["count"], example_sessions=_sessions(raw))


def _sessions(raw: Any) -> tuple[Session, ...]:
    return tuple(Session(date.fromisoformat(s)) for s in raw["example_sessions"])
