"""Writing and reading artifacts (ADR 0006, Artifacts; D2, D3 on #65).

A version is `<run dir>/artifacts/<kind>/v<n>/` with `data.parquet` and `manifest.json`
(kind, version, the fingerprint of the run result). The store knows the layout, the file
formats and the atomic write; what is current and whether an existing version may be
reused is Analysis's (D2, D10 on #65).
"""

from __future__ import annotations

import errno
import json
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

import pyarrow as pa
import pyarrow.parquet as pq

from windtunnel.persistence.canonical_json import canonical_json
from windtunnel.persistence.errors import PersistenceError

ARTIFACTS_DIR: Final = "artifacts"
ARTIFACT_MANIFEST_FILE: Final = "manifest.json"
ARTIFACT_DATA_FILE: Final = "data.parquet"


class ArtifactColumnType(StrEnum):
    """The column types of an artifact table: those of the run result (ADR 0006, Column
    types; D3 on #65) and a ratio at scale 12 (ADR 0006, Artifacts; #176). Every column
    is nullable."""

    STRING = "string"
    INT64 = "int64"
    DATE32 = "date32"
    DECIMAL_SCALE_2 = "decimal128(38, 2)"
    DECIMAL_SCALE_6 = "decimal128(38, 6)"
    DECIMAL_SCALE_12 = "decimal128(38, 12)"


_ARROW_TYPES: Final[dict[ArtifactColumnType, pa.DataType]] = {
    ArtifactColumnType.STRING: pa.string(),
    ArtifactColumnType.INT64: pa.int64(),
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
    schema = _schema(columns)
    table = pa.Table.from_pylist([dict(row) for row in rows], schema=schema)
    final = _version_dir(run_dir, manifest.kind, manifest.version)
    final.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(dir=final.parent, prefix=f".tmp-v{manifest.version}-"))
    try:
        # mkdtemp creates 0700; the version gets the mode of its kind directory, which
        # mkdir created under the umask like the rest of the run directory.
        temporary.chmod(final.parent.stat().st_mode & 0o777)
        pq.write_table(table, temporary / ARTIFACT_DATA_FILE)
        (temporary / ARTIFACT_MANIFEST_FILE).write_bytes(
            canonical_json(
                {
                    "kind": manifest.kind,
                    "version": manifest.version,
                    "fingerprint": manifest.fingerprint,
                }
            )
        )
        try:
            temporary.rename(final)
        except OSError as error:
            if error.errno not in (errno.EEXIST, errno.ENOTEMPTY):
                raise PersistenceError(f"cannot rename to {final}: {error}") from error
            existing = _read(final, schema)
            shutil.rmtree(temporary)
            return existing
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return None


def read_artifact(
    run_dir: Path, kind: str, version: int, columns: ArtifactColumns
) -> StoredArtifact | None:
    """The stored version `v<version>` of `kind` in `run_dir`; None if there is none."""
    path = _version_dir(run_dir, kind, version)
    return _read(path, _schema(columns)) if path.is_dir() else None


def _read(path: Path, schema: pa.Schema) -> StoredArtifact:
    stored = json.loads((path / ARTIFACT_MANIFEST_FILE).read_bytes())
    manifest = ArtifactManifest(
        kind=stored["kind"], version=stored["version"], fingerprint=stored["fingerprint"]
    )
    # Read as stored, not cast to `schema`, so a changed layout cannot pass as equal.
    table = pq.read_table(path / ARTIFACT_DATA_FILE)
    if not table.schema.equals(schema):
        raise PersistenceError(
            f"{path}: the stored columns ({table.schema.to_string(show_schema_metadata=False)})"
            f" differ from the current ones ({schema.to_string(show_schema_metadata=False)})"
        )
    return StoredArtifact(manifest, tuple(table.to_pylist()))
