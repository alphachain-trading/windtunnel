"""Writing and reading trace records (ADR 0006, Trace records; D4, D5, D11 on #41).

One trace kind of one strategy is the table directory
`<run dir>/trace/strategy/<strategy ID>/<kind>/`, written through the shared table
directory (module `table_dir`): `data.parquet` with the columns `session`, `intent_id`
and the kind's fields in declared order, rows in emission order, every column nullable;
`manifest.json` with exactly `trace_schema_version`, `component_kind`, `component` and
`kind`. A stored kind is never overwritten: it is reused if its manifest and rows equal
the new ones and fails otherwise.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Final

import pyarrow as pa
import pyarrow.parquet as pq

from windtunnel.kernel import TraceFieldType, TraceSchema
from windtunnel.persistence.errors import PersistenceError
from windtunnel.persistence.table_dir import DATA_FILE, read_table_dir, write_table_dir

TRACE_SCHEMA_VERSION: Final = 1
TRACE_DIR: Final = "trace"
# The component kind of a strategy's trace records, in the path and the manifest.
STRATEGY: Final = "strategy"

ARROW_TYPES: Final[Mapping[TraceFieldType, pa.DataType]] = {
    TraceFieldType.BOOL: pa.bool_(),
    TraceFieldType.INT: pa.int64(),
    TraceFieldType.FLOAT: pa.float64(),
    TraceFieldType.STR: pa.string(),
    TraceFieldType.SESSION: pa.date32(),
}
# The columns the framework adds before the kind's fields.
FRAMEWORK_COLUMNS: Final[tuple[tuple[str, pa.DataType], ...]] = (
    ("session", pa.date32()),
    ("intent_id", pa.string()),
)

type TraceRow = Mapping[str, object]


@dataclass(frozen=True, slots=True)
class TraceManifest:
    """`manifest.json` of one stored trace kind."""

    trace_schema_version: int
    component_kind: str
    component: str
    kind: str


@dataclass(frozen=True, slots=True)
class TraceTable:
    """One stored trace kind: its manifest, its column names and its rows in emission
    order, as dicts; `session` and session fields are dates."""

    manifest: TraceManifest
    columns: tuple[str, ...]
    rows: tuple[dict[str, object], ...]


def trace_kind_dir(run_dir: Path, strategy_id: str, kind: str) -> Path:
    """The directory of a strategy's trace kind in `run_dir`."""
    return run_dir / TRACE_DIR / STRATEGY / strategy_id / kind


def _schema(schema: TraceSchema) -> pa.Schema:
    return pa.schema([*FRAMEWORK_COLUMNS, *((f, ARROW_TYPES[t]) for f, t in schema.items())])


def _manifest(strategy_id: str, kind: str) -> TraceManifest:
    return TraceManifest(TRACE_SCHEMA_VERSION, STRATEGY, strategy_id, kind)


def store_trace(
    run_dir: Path, strategy_id: str, kind: str, schema: TraceSchema, rows: Sequence[TraceRow]
) -> bool:
    """Store a strategy's trace kind in `run_dir`; True if written, False if an equal one
    was stored already.

    A stored kind whose manifest or rows differ is never overwritten: `PersistenceError`
    names its path.
    """
    path = trace_kind_dir(run_dir, strategy_id, kind)
    manifest = _manifest(strategy_id, kind)
    existing = write_table_dir(path, _manifest_json(manifest), _schema(schema), rows)
    if existing is None:
        return True
    if existing.manifest != _manifest_json(manifest) or existing.rows != tuple(
        dict(row) for row in rows
    ):
        raise PersistenceError(
            f"{path}: the stored trace kind {kind!r} of strategy {strategy_id!r} differs from "
            "the one of this run; it is never overwritten"
        )
    return False


def _manifest_json(manifest: TraceManifest) -> dict[str, object]:
    return asdict(manifest)


def read_trace(run_dir: Path, strategy_id: str, kind: str) -> TraceTable:
    """The stored trace kind `kind` of the strategy `strategy_id` in `run_dir`.

    A kind that is not stored raises `PersistenceError` naming the remedy: a repeat run
    under `verify` with the kind in the trace selection. A `trace_schema_version` other
    than the current one is refused.
    """
    path = trace_kind_dir(run_dir, strategy_id, kind)
    if not (path / DATA_FILE).is_file():
        raise PersistenceError(
            f"{path}: trace kind {kind!r} of strategy {strategy_id!r} is not stored; add it "
            f"with a repeat run under on_existing_run 'verify' with {kind!r} in trace"
        )
    # The kind's schema belongs to the code that wrote it, so the columns are read as stored.
    columns = pq.read_schema(path / DATA_FILE)
    stored = read_table_dir(path, columns)
    assert stored is not None  # the directory exists
    version = stored.manifest.get("trace_schema_version")
    if version != TRACE_SCHEMA_VERSION:
        raise PersistenceError(
            f"{path}: trace_schema_version {version!r}, only {TRACE_SCHEMA_VERSION} is read; "
            "re-run to store it in the current layout"
        )
    return TraceTable(TraceManifest(**stored.manifest), tuple(columns.names), stored.rows)
