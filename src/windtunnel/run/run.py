"""The Run layer: run config in, stored run result out (ADR 0008, Wiring)."""

from __future__ import annotations

from pathlib import Path

from windtunnel.kernel import Provenance, RunConfig, RunResult


def run_config_id(config: RunConfig) -> str:
    """SHA-256 of the canonical run config."""
    raise NotImplementedError


def run_id(config_id: str, provenance: Provenance) -> str:
    """SHA-256 of the canonical pair (run config ID, provenance)."""
    raise NotImplementedError


def run(config: RunConfig, *, data_root: Path | None = None) -> RunResult:
    """Runs `config` and returns its stored run result.

    The data root is `data_root`, else `WINDTUNNEL_DATA` (ADR 0002). Fails before the
    first step if the run ID already exists under `<data root>/runs/`.
    """
    raise NotImplementedError
