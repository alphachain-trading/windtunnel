"""The content an importer hands to the writer."""

from __future__ import annotations

from dataclasses import dataclass

import pyarrow as pa


@dataclass(frozen=True)
class SnapshotContent:
    """The tables of one snapshot before writing, in the long format of ADR 0002.

    Produced by a source's importer (Stage 1: the synthetic generator) and checked by
    the writer. `calendar_timezone` is the exchange's IANA time zone name; `importer`
    names the importer for the manifest.
    """

    bars: pa.Table
    dividends: pa.Table
    splits: pa.Table
    instruments: pa.Table
    calendar: pa.Table
    calendar_timezone: str
    importer: str

    def table(self, name: str) -> pa.Table:
        """The table with the given snapshot table name."""
        tables = {
            "bars": self.bars,
            "dividends": self.dividends,
            "splits": self.splits,
            "instruments": self.instruments,
            "calendar": self.calendar,
        }
        return tables[name]
