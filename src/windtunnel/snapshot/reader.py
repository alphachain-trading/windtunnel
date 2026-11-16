"""The snapshot reader (ADR 0002, Reading).

The reader loads a snapshot by snapshot ID into an immutable `Snapshot`: the typed
manifest and one Arrow table per snapshot table, in the long format of the files. It
does not pivot or convert; the Engine builds the data view (#53). Verifying file hashes
and rejecting an unknown snapshot schema version belong to Run (#54).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from windtunnel.snapshot import schema
from windtunnel.snapshot.errors import SnapshotNotFoundError
from windtunnel.snapshot.manifest import Manifest, parse_manifest

_SNAPSHOT_ID = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class Snapshot:
    """A snapshot loaded from a snapshot store."""

    snapshot_id: str
    manifest: Manifest
    bars: pa.Table
    dividends: pa.Table
    splits: pa.Table
    instruments: pa.Table
    calendar: pa.Table


def read_snapshot(store: Path, snapshot_id: str) -> Snapshot:
    """Load the snapshot with the given snapshot ID from a snapshot store."""
    if not _SNAPSHOT_ID.fullmatch(snapshot_id):
        raise ValueError(f"not a snapshot ID (64 lowercase hex characters): {snapshot_id!r}")
    directory = store / snapshot_id
    if not directory.is_dir():
        raise SnapshotNotFoundError(f"no snapshot {snapshot_id} in {store}")
    manifest = parse_manifest((directory / schema.MANIFEST_FILE).read_bytes())
    tables = {
        name: pq.read_table(directory / schema.file_name(name)) for name in schema.TABLE_NAMES
    }
    return Snapshot(snapshot_id=snapshot_id, manifest=manifest, **tables)
