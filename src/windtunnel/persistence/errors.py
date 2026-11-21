"""Errors of Persistence (ADR 0006, Layout and writing)."""

from __future__ import annotations

from pathlib import Path


class PersistenceError(RuntimeError):
    """A run result cannot be written or read; nothing is left under the base."""


class OffScaleDecimalError(PersistenceError):
    """A `Decimal` is not exactly representable in its decimal column."""


class DuplicateKeyError(PersistenceError):
    """A result table has a key twice, so its row order and digest would be ambiguous."""


class FingerprintMismatchError(PersistenceError):
    """A repeat run's fingerprint differs from the stored run result's (ADR 0006).

    The existing run result stays untouched; the new one was moved complete to
    `mismatch_dir`. `differing_tables` names the tables whose digests differ.
    """

    def __init__(
        self, run_id: str, existing: Path, mismatch_dir: Path, differing_tables: tuple[str, ...]
    ) -> None:
        super().__init__(
            f"run ID {run_id}: the new result differs from the stored run result in "
            f"{', '.join(differing_tables)}; stored: {existing}, new: {mismatch_dir}"
        )
        self.run_id = run_id
        self.existing = existing
        self.mismatch_dir = mismatch_dir
        self.differing_tables = differing_tables
