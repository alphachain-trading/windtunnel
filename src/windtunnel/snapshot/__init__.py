"""`windtunnel.snapshot`, ADR 0008 row "Data (snapshots)".

Snapshot writer, reader and the synthetic source (ADR 0002).

See docs/adr/0008-architecture.md
"""

from windtunnel.snapshot.content import SnapshotContent
from windtunnel.snapshot.errors import (
    SnapshotError,
    SnapshotExistsError,
    SnapshotNotFoundError,
    SnapshotRequestError,
    SnapshotWriteError,
)
from windtunnel.snapshot.manifest import Manifest
from windtunnel.snapshot.reader import Snapshot, find_snapshot, read_snapshot
from windtunnel.snapshot.request import (
    Bar,
    CalendarParameters,
    Dividend,
    ExplicitParameters,
    SnapshotRequest,
    SourceParameters,
    Split,
    SyntheticParameters,
    YfinanceParameters,
)
from windtunnel.snapshot.writer import build_snapshot, write_snapshot

__all__ = [
    "Bar",
    "CalendarParameters",
    "Dividend",
    "ExplicitParameters",
    "Manifest",
    "Snapshot",
    "SnapshotContent",
    "SnapshotError",
    "SnapshotExistsError",
    "SnapshotNotFoundError",
    "SnapshotRequest",
    "SnapshotRequestError",
    "SnapshotWriteError",
    "SourceParameters",
    "Split",
    "SyntheticParameters",
    "YfinanceParameters",
    "build_snapshot",
    "find_snapshot",
    "read_snapshot",
    "write_snapshot",
]
