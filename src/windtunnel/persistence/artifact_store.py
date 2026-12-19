"""Writing and reading artifacts (ADR 0006, Artifacts; D2, D3 on #65).

A version is `<run dir>/artifacts/<kind>/v<n>/` with `data.parquet` and `manifest.json`
(kind, version, the fingerprint of the run result). The store knows the layout and the
manifest; the file formats and the atomic write are the shared table directory's (module
`table_dir`, O5 in D11 on #220); what is current and whether an existing version may be
reused is Analysis's (D2, D10 on #65).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

import pyarrow as pa

from windtunnel.persistence.table_dir import StoredTable, read_table_dir, write_table_dir

ARTIFACTS_DIR: Final = "artifacts"


class ArtifactColumnType(StrEnum):
    """The column types of an artifact table: those of the run result (ADR 0006, Column
    types; D3 on #65), a ratio at scale 12 (ADR 0006, Artifacts; #176) and a flag (#188).
    Every column is nullable."""

    STRING = "string"
    INT64 = "int64"
    BOOL = "bool"
    DATE32 = "date32"
    DECIMAL_SCALE_2 = "decimal128(38, 2)"
    DECIMAL_SCALE_6 = "decimal128(38, 6)"
    DECIMAL_SCALE_12 = "decimal128(38, 12)"


_ARROW_TYPES: Final[dict[ArtifactColumnType, pa.DataType]] = {
    ArtifactColumnType.STRING: pa.string(),
    ArtifactColumnType.INT64: pa.int64(),
    ArtifactColumnType.BOOL: pa.bool_(),
    ArtifactColumnType.DATE32: pa.date32(),
    ArtifactColumnType.DECIMAL_SCALE_2: pa.decimal128(38, 2),
    ArtifactColumnType.DECIMAL_SCALE_6: pa.decimal128(38, 6),
    ArtifactColumnType.DECIMAL_SCALE_12: pa.decimal128(38, 12),
}

type ArtifactColumns = Sequence[tuple[str, ArtifactColumnType]]
type ArtifactRow = Mapping[str, object]


@dataclass(frozen=True, slots=True)
class ArtifactManifest:
    """`manifest.json` of an artifact version."""

    kind: str
    version: int
    fingerprint: str


@dataclass(frozen=True, slots=True)
class StoredArtifact:
    """An artifact version as read back: its manifest and its rows, values as stored."""

    manifest: ArtifactManifest
    rows: tuple[dict[str, object], ...]


def _schema(columns: ArtifactColumns) -> pa.Schema:
    return pa.schema([(name, _ARROW_TYPES[kind]) for name, kind in columns])


def _version_dir(run_dir: Path, kind: str, version: int) -> Path:
    return run_dir / ARTIFACTS_DIR / kind / f"v{version}"


def write_artifact(
    run_dir: Path, manifest: ArtifactManifest, columns: ArtifactColumns, rows: Sequence[ArtifactRow]
) -> StoredArtifact | None:
    """Write an artifact version atomically; None if it is new.

    Writes to a fresh `artifacts/<kind>/.tmp-v<n>-*/`, the manifest last, then renames it
    to `v<n>/`. If `v<n>/` already exists, written by an earlier or a concurrent run, the
    new one is discarded and the existing one is returned as read back, for the caller to
    compare; it is never overwritten.
    """
    existing = write_table_dir(
        _version_dir(run_dir, manifest.kind, manifest.version),
        {"kind": manifest.kind, "version": manifest.version, "fingerprint": manifest.fingerprint},
        _schema(columns),
        rows,
    )
    return None if existing is None else _artifact(existing)


def read_artifact(
    run_dir: Path, kind: str, version: int, columns: ArtifactColumns
) -> StoredArtifact | None:
    """The stored version `v<version>` of `kind` in `run_dir`; None if there is none."""
    stored = read_table_dir(_version_dir(run_dir, kind, version), _schema(columns))
    return None if stored is None else _artifact(stored)


def _artifact(stored: StoredTable) -> StoredArtifact:
    manifest = ArtifactManifest(
        kind=stored.manifest["kind"],
        version=stored.manifest["version"],
        fingerprint=stored.manifest["fingerprint"],
    )
    return StoredArtifact(manifest, stored.rows)
