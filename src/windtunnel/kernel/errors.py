"""The error every layer raises when a run fails."""


class RunError(Exception):
    """A run failed; no run result is written.

    Also raised for anything the current stage does not implement, so it never passes
    silently.
    """
