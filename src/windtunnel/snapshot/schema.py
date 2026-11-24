"""The snapshot schema: tables, columns, types and constants (ADR 0002, Format and layout)."""

from __future__ import annotations

from typing import Final

import pyarrow as pa

SNAPSHOT_SCHEMA_VERSION: Final = 2
PRICE_BASIS: Final = "split_adjusted"
MANIFEST_FILE: Final = "manifest.json"
DATA_QUALITY_FILE: Final = "data_quality.json"

# The data-quality report (ADR 0002, Data-quality report): the absolute close-to-close
# return above which a bar is an outlier, and the number of example sessions per category.
OUTLIER_RETURN_THRESHOLD: Final = 0.3
MAX_EXAMPLE_SESSIONS: Final = 5

UTC_INSTANT: Final = pa.timestamp("ns", tz="UTC")


def _schema(fields: list[tuple[str, pa.DataType]]) -> pa.Schema:
    return pa.schema(fields)


BARS: Final = _schema(
    [
        ("instrument", pa.string()),
        ("session", pa.date32()),
        ("available_at", UTC_INSTANT),
        ("open", pa.float64()),
        ("high", pa.float64()),
        ("low", pa.float64()),
        ("close", pa.float64()),
        ("volume", pa.float64()),
    ]
)
DIVIDENDS: Final = _schema(
    [
        ("instrument", pa.string()),
        ("ex_session", pa.date32()),
        ("available_at", UTC_INSTANT),
        ("cash_per_share", pa.float64()),
    ]
)
# `ratio` is the number of new shares per old share: a 2-for-1 split has ratio 2, a
# 1-for-10 reverse split has ratio 0.1 (ADR 0002, amended for #68). Every importer maps
# its source to this meaning.
SPLITS: Final = _schema(
    [
        ("instrument", pa.string()),
        ("ex_session", pa.date32()),
        ("available_at", UTC_INSTANT),
        ("ratio", pa.float64()),
    ]
)
CALENDAR: Final = _schema(
    [
        ("session", pa.date32()),
        ("open", UTC_INSTANT),
        ("close", UTC_INSTANT),
    ]
)
# The instruments table starts with these columns; every further column is a
# per-instrument attribute of type string.
INSTRUMENTS_LEADING: Final = _schema(
    [
        ("instrument", pa.string()),
        ("fetched_at", UTC_INSTANT),
    ]
)
INSTRUMENT_ATTRIBUTE_TYPE: Final = pa.string()

TABLE_NAMES: Final = ("bars", "dividends", "splits", "instruments", "calendar")

# Columns that must never be null, per table.
NON_NULL_COLUMNS: Final = {
    "bars": ("instrument", "session", "available_at"),
    "dividends": ("instrument", "ex_session", "available_at", "cash_per_share"),
    "splits": ("instrument", "ex_session", "available_at", "ratio"),
    "instruments": ("instrument", "fetched_at"),
    "calendar": ("session", "open", "close"),
}

# Sort keys the writer applies before writing, per table.
SORT_KEYS: Final = {
    "bars": ("instrument", "session"),
    "dividends": ("instrument", "ex_session"),
    "splits": ("instrument", "ex_session"),
    "instruments": ("instrument",),
    "calendar": ("session",),
}


def file_name(table: str) -> str:
    """The file name of a snapshot table inside a snapshot directory."""
    return f"{table}.parquet"
