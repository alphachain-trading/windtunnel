"""`windtunnel.persistence`, ADR 0008 row "Persistence".

See docs/adr/0008-architecture.md
"""

from windtunnel.persistence.errors import (
    DuplicateKeyError,
    OffScaleDecimalError,
    PersistenceError,
)
from windtunnel.persistence.run_result_store import (
    RESULT_SCHEMA_VERSION,
    RunResultExistsError,
    StoredRunResult,
    read_run_result,
    write_run_result,
)

__all__ = [
    "RESULT_SCHEMA_VERSION",
    "DuplicateKeyError",
    "OffScaleDecimalError",
    "PersistenceError",
    "RunResultExistsError",
    "StoredRunResult",
    "read_run_result",
    "write_run_result",
]
