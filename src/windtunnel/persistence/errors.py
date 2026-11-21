"""Errors of Persistence (ADR 0006, Layout and writing)."""

from __future__ import annotations


class PersistenceError(RuntimeError):
    """A run result cannot be written or read; nothing is left under the base."""


class OffScaleDecimalError(PersistenceError):
    """A `Decimal` is not exactly representable in its decimal column."""


class DuplicateKeyError(PersistenceError):
    """A result table has a key twice, so its row order and digest would be ambiguous."""
