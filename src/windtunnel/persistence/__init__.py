"""`windtunnel.persistence`, ADR 0008 row "Persistence".

See docs/adr/0008-architecture.md
"""

from windtunnel.persistence.artifact_store import (
    ArtifactColumns,
    ArtifactColumnType,
    ArtifactManifest,
    ArtifactRow,
    StoredArtifact,
    read_artifact,
    write_artifact,
)
from windtunnel.persistence.errors import (
    DuplicateKeyError,
    FingerprintMismatchError,
    OffScaleDecimalError,
    PersistenceError,
)
from windtunnel.persistence.run_result_store import (
    RESULT_SCHEMA_VERSION,
    StoredRun,
    StoredRunResult,
    read_run_result,
    stored_run_dir,
    write_run_result,
)
from windtunnel.persistence.trace_store import (
    TRACE_SCHEMA_VERSION,
    TraceManifest,
    TraceTable,
    read_trace,
    store_trace,
    trace_kind_dir,
)

__all__ = [
    "RESULT_SCHEMA_VERSION",
    "TRACE_SCHEMA_VERSION",
    "ArtifactColumnType",
    "ArtifactColumns",
    "ArtifactManifest",
    "ArtifactRow",
    "DuplicateKeyError",
    "FingerprintMismatchError",
    "OffScaleDecimalError",
    "PersistenceError",
    "StoredArtifact",
    "StoredRun",
    "StoredRunResult",
    "TraceManifest",
    "TraceTable",
    "read_artifact",
    "read_run_result",
    "read_trace",
    "store_trace",
    "stored_run_dir",
    "trace_kind_dir",
    "write_artifact",
    "write_run_result",
]
