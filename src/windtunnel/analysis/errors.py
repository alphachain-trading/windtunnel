"""Errors of Analysis."""

from __future__ import annotations


class AnalysisError(RuntimeError):
    """A stored run result cannot be analysed, or a stored artifact is stale or differs
    from the recomputed one (ADR 0006, Artifacts)."""
