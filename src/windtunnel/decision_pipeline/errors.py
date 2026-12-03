"""Errors of the decision pipeline."""

from __future__ import annotations


class DecisionPipelineError(RuntimeError):
    """A strategy or component broke the pipeline's contract; the run fails."""
