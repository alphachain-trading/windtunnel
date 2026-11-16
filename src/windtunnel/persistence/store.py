"""Writing and reading run results (ADR 0006, Layout and writing)."""

from __future__ import annotations

from pathlib import Path

from windtunnel.kernel import RunResult

RESULT_SCHEMA_VERSION = 1


def write_run_result(base: Path, result: RunResult) -> Path:
    """Writes `<base>/<run ID>/` atomically and returns it.

    An off-scale `Decimal` fails with nothing written. An existing run ID fails (#64 adds
    repeat runs).
    """
    raise NotImplementedError


def read_run_result(base: Path, run_id: str) -> RunResult:
    raise NotImplementedError
