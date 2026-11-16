"""Writing and reading run results (ADR 0006, Layout and writing).

Stage 1 subset (#53): `manifest.json` (result schema version, run ID, run config ID,
snapshot ID), `run_config.json` and `tables/*.parquet`; the fingerprint and the other
JSON files are #64.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from windtunnel.kernel import ResultTables, RunConfig, RunResult

RESULT_SCHEMA_VERSION: Final = 1


@dataclass(frozen=True, slots=True)
class StoredRunResult:
    """A run result as loaded back from its directory."""

    result_schema_version: int
    run_id: str
    run_config_id: str
    snapshot_id: str
    run_config: RunConfig
    tables: ResultTables


def write_run_result(base: Path, result: RunResult) -> Path:
    """Write atomically to `<base>/<run ID>/` and return that directory.

    An off-scale `Decimal` is an error and nothing is written.
    """
    raise NotImplementedError("#53: implemented in the Persistence commit")


def read_run_result(run_dir: Path) -> StoredRunResult:
    """Load a stored run result; any other result schema version is rejected."""
    raise NotImplementedError("#53: implemented in the Persistence commit")
