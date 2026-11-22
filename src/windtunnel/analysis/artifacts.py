"""The stale rule of artifacts, in one place (ADR 0006, Artifacts; D2, D4, D10 on #65).

Analysis owns the current version of each kind and reads only that one. A stored version
is used only if its manifest names that kind, version and the run result's fingerprint;
on a collision while writing, also only if its rows equal the recomputed ones.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from windtunnel.analysis.errors import AnalysisError
from windtunnel.persistence import (
    ArtifactColumns,
    ArtifactManifest,
    StoredArtifact,
    read_artifact,
    read_run_result,
    write_artifact,
)


def _check_manifest(stored: StoredArtifact, expected: ArtifactManifest, path: Path) -> None:
    if stored.manifest != expected:
        raise AnalysisError(
            f"{path}: stale artifact: its manifest names {stored.manifest.kind} "
            f"v{stored.manifest.version} of fingerprint {stored.manifest.fingerprint}, the "
            f"run result is {expected.kind} v{expected.version} of fingerprint "
            f"{expected.fingerprint}"
        )


def store_artifact(
    run_dir: Path,
    expected: ArtifactManifest,
    columns: ArtifactColumns,
    rows: Sequence[dict[str, object]],
) -> None:
    """Write the current version; an existing one is reused only if it equals `rows`."""
    existing = write_artifact(run_dir, expected, columns, rows)
    if existing is None:
        return
    path = run_dir / "artifacts" / expected.kind / f"v{expected.version}"
    _check_manifest(existing, expected, path)
    if existing.rows != tuple(rows):
        raise AnalysisError(
            f"{path}: the stored values differ from the recomputed ones; the computation "
            f"of {expected.kind} changed without a version bump"
        )


def read_current(
    run_dir: Path, kind: str, version: int, columns: ArtifactColumns
) -> tuple[dict[str, object], ...]:
    """The rows of the current version of `kind`; a missing or stale one fails."""
    expected = ArtifactManifest(kind, version, read_run_result(run_dir).fingerprint)
    path = run_dir / "artifacts" / kind / f"v{version}"
    stored = read_artifact(run_dir, kind, version, columns)
    if stored is None:
        raise AnalysisError(f"{path}: no {kind} v{version}; Run writes it")
    _check_manifest(stored, expected, path)
    return stored.rows
