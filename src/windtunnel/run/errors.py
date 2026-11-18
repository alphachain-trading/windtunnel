"""The Run layer's error, shared by Run and the data root resolution."""


class RunError(RuntimeError):
    """Run refuses or cannot complete a run; no run result is left."""
