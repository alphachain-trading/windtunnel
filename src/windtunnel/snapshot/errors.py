"""Errors of the snapshot package."""


class SnapshotError(Exception):
    """Base class of every error raised by `windtunnel.snapshot`."""


class SnapshotRequestError(SnapshotError):
    """A snapshot request is invalid or asks for something not implemented."""


class SnapshotWriteError(SnapshotError):
    """The writer refuses a snapshot; nothing is left in the snapshot store."""


class SnapshotExistsError(SnapshotWriteError):
    """A snapshot with the same snapshot ID already exists in the snapshot store."""


class SnapshotNotFoundError(SnapshotError):
    """The snapshot store holds no snapshot with the requested snapshot ID."""
