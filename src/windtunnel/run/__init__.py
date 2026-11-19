"""`windtunnel.run`, ADR 0008 row "Run".

See docs/adr/0008-architecture.md
"""

from windtunnel.run.data_root import DataRootSource, ResolvedDataRoot, resolve_data_root
from windtunnel.run.errors import RunError
from windtunnel.run.logs import configure_console_logging
from windtunnel.run.runner import CompletedRun, run

__all__ = [
    "CompletedRun",
    "DataRootSource",
    "ResolvedDataRoot",
    "RunError",
    "configure_console_logging",
    "resolve_data_root",
    "run",
]
