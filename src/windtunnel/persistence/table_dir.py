"""The atomic one-table directory, shared by artifacts and trace records (ADR 0006,
Artifacts, Trace records; O5 in D11 on #220; D1 on #225).

A table directory holds `data.parquet`, one table, and `manifest.json` in canonical JSON.
It is written to a temporary directory `.tmp-<final directory name>-*` beside it, the
manifest last, and renamed; it is never overwritten. Its user owns the column types, the
manifest's fields and the path.
"""

from __future__ import annotations

import errno
import json
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, cast

import pyarrow as pa
import pyarrow.parquet as pq

from windtunnel.kernel import JsonValue, canonical_json
from windtunnel.persistence.errors import PersistenceError

MANIFEST_FILE: Final = "manifest.json"
DATA_FILE: Final = "data.parquet"


@dataclass(frozen=True, slots=True)
class StoredTable:
    """A table directory as read back: its manifest as stored JSON and its rows, values as
    stored."""

    manifest: Mapping[str, Any]
    rows: tuple[dict[str, object], ...]


def write_table_dir(
    final: Path,
    manifest: Mapping[str, object],
    schema: pa.Schema,
    rows: Sequence[Mapping[str, object]],
) -> StoredTable | None:
    """Write the table directory `final` atomically; None if it is new.

    Writes to a fresh `.tmp-<final name>-*/` beside `final`, the manifest last, then
    renames it to `final`. If `final` already exists, written by an earlier or a concurrent
    run, the new one is discarded and the existing one is returned as read back, for the
    caller to compare; it is never overwritten.
    """
    table = pa.Table.from_pylist([dict(row) for row in rows], schema=schema)
    final.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(dir=final.parent, prefix=f".tmp-{final.name}-"))
    try:
        # mkdtemp creates 0700; the directory gets the mode of its parent, which mkdir
        # created under the umask like the rest of the run directory.
        temporary.chmod(final.parent.stat().st_mode & 0o777)
        pq.write_table(table, temporary / DATA_FILE)
        (temporary / MANIFEST_FILE).write_bytes(canonical_json(cast(JsonValue, dict(manifest))))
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


def read_table_dir(path: Path, schema: pa.Schema) -> StoredTable | None:
    """The table directory `path`; None if there is none."""
    return _read(path, schema) if path.is_dir() else None


def _read(path: Path, schema: pa.Schema) -> StoredTable:
    manifest = json.loads((path / MANIFEST_FILE).read_bytes())
    # Read as stored, not cast to `schema`, so a changed layout cannot pass as equal.
    table = pq.read_table(path / DATA_FILE)
    if not table.schema.equals(schema):
        raise PersistenceError(
            f"{path}: the stored columns ({table.schema.to_string(show_schema_metadata=False)})"
            f" differ from the current ones ({schema.to_string(show_schema_metadata=False)})"
        )
    return StoredTable(manifest, tuple(table.to_pylist()))
