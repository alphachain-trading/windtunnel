"""The snapshot reader (ADR 0002, Reading).

The reader loads a snapshot by snapshot ID into an immutable `Snapshot`: the typed
manifest, the typed data-quality report and one Arrow table per snapshot table, in the
long format of the files. It does not pivot or convert; the Engine builds the data view (#53).

`read_snapshot` verifies the manifest against the snapshot ID and every file against its
hash in the manifest, and rejects an unknown snapshot schema version, with a
`SnapshotError`; there is no unverified read.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from windtunnel.kernel import Instrument, Session, SplitFactors
from windtunnel.snapshot import schema
from windtunnel.snapshot.data_quality import DataQualityReport, report_from_json
from windtunnel.snapshot.errors import SnapshotError, SnapshotNotFoundError
from windtunnel.snapshot.manifest import (
    Manifest,
    has_current_schema_version,
    parse_manifest,
    snapshot_id_of,
)
from windtunnel.snapshot.request import SnapshotRequest

_SNAPSHOT_ID = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class Snapshot:
    """A snapshot loaded from a snapshot store."""

    snapshot_id: str
    manifest: Manifest
    data_quality: DataQualityReport
    bars: pa.Table
    dividends: pa.Table
    splits: pa.Table
    instruments: pa.Table
    calendar: pa.Table

    def split_factors(self) -> SplitFactors:
        """The cumulative split factors of every split in the snapshot (ADR 0001,
        Point-in-time units)."""
        return SplitFactors(
            (Instrument(row["instrument"]), Session(row["ex_session"]), row["ratio"])
            for row in self.splits.to_pylist()
        )


def read_snapshot(store: Path, snapshot_id: str) -> Snapshot:
    """Load the snapshot with the given snapshot ID from a snapshot store."""
    if not _SNAPSHOT_ID.fullmatch(snapshot_id):
        raise ValueError(f"not a snapshot ID (64 lowercase hex characters): {snapshot_id!r}")
    directory = store / snapshot_id
    if not directory.is_dir():
        raise SnapshotNotFoundError(f"no snapshot {snapshot_id} in {store}")
    try:
        manifest_data = (directory / schema.MANIFEST_FILE).read_bytes()
    except FileNotFoundError:
        raise SnapshotError(f"snapshot {snapshot_id}: {schema.MANIFEST_FILE} is missing") from None
    if snapshot_id_of(manifest_data) != snapshot_id:
        raise SnapshotError(
            f"snapshot {snapshot_id}: {schema.MANIFEST_FILE} does not hash to the snapshot ID"
        )
    manifest = parse_manifest(manifest_data)
    report = _verified(directory, schema.DATA_QUALITY_FILE, manifest)
    tables = {
        name: pq.read_table(pa.BufferReader(_verified(directory, schema.file_name(name), manifest)))
        for name in schema.TABLE_NAMES
    }
    return Snapshot(
        snapshot_id=snapshot_id,
        manifest=manifest,
        data_quality=report_from_json(json.loads(report.to_pybytes())),
        **tables,
    )


def _verified(directory: Path, file: str, manifest: Manifest) -> pa.Buffer:
    """The bytes of a snapshot file, verified against its hash in the manifest."""
    snapshot_id = directory.name
    expected = manifest.file_hashes.get(file)
    if expected is None:
        raise SnapshotError(f"snapshot {snapshot_id}: the manifest lists no hash for {file}")
    try:
        # An Arrow-owned buffer, not Python `bytes`: pyarrow releases the parsed
        # buffer on its thread pool, possibly after interpreter finalisation, and
        # releasing a Python-owned buffer needs the GIL (#129).
        with pa.OSFile(str(directory / file), "rb") as source:
            buffer = source.read_buffer()
    except FileNotFoundError:
        raise SnapshotError(f"snapshot {snapshot_id}: {file} is listed but missing") from None
    if hashlib.sha256(buffer).hexdigest() != expected:
        raise SnapshotError(
            f"snapshot {snapshot_id}: {file} does not match its hash in the manifest"
        )
    return buffer


def find_snapshot(store: Path, request: SnapshotRequest) -> str | None:
    """The snapshot ID of the snapshot built from a snapshot request equal to `request`.

    Every build gets its own snapshot ID (creation metadata), so this is how a caller
    reuses a snapshot instead of building it again. Returns None when no snapshot in the
    store matches; more than one match raises `SnapshotError`, never a silent choice.
    A snapshot of another snapshot schema version never matches. A store that is not a
    directory raises `SnapshotError`.
    """
    if not store.is_dir():
        raise SnapshotError(f"snapshot store {store} is not a directory")
    matches = sorted(
        directory.name
        for directory in store.iterdir()
        if _SNAPSHOT_ID.fullmatch(directory.name)
        and has_current_schema_version(data := (directory / schema.MANIFEST_FILE).read_bytes())
        and parse_manifest(data).snapshot_request == request
    )
    if len(matches) > 1:
        raise SnapshotError(
            f"{len(matches)} snapshots in {store} match the snapshot request: {matches}"
        )
    return matches[0] if matches else None
