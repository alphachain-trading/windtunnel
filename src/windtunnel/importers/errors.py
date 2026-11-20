"""Errors of the importers."""

from windtunnel.snapshot import SnapshotError


class SourceResponseError(SnapshotError):
    """A source failed, or its response cannot be mapped to the snapshot format."""
