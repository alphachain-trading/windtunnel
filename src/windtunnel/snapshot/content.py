"""The content an importer hands to the writer."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

import pyarrow as pa


@dataclass(frozen=True)
class SnapshotContent:
    """The tables of one snapshot before writing, in the long format of ADR 0002.

    Produced by a source's importer (e.g. the synthetic generator or the yfinance
    importer) and checked by the writer. `calendar_timezone` is the exchange's IANA time
    zone name; `importer` names the importer for the manifest. `library_versions` maps
    each library the importer used (e.g. its source's client and calendar library) to its
    version; the writer adds them to the manifest's library versions.
    """

    bars: pa.Table
    dividends: pa.Table
    splits: pa.Table
    instruments: pa.Table
    calendar: pa.Table
    calendar_timezone: str
    importer: str
    library_versions: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "library_versions", MappingProxyType(dict(self.library_versions)))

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
