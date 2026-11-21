"""`windtunnel.run`, ADR 0008 row "Run".

See docs/adr/0008-architecture.md
"""

from windtunnel.run.data_root import DataRootSource, ResolvedDataRoot, resolve_data_root
from windtunnel.run.errors import RunError
from windtunnel.run.logs import configure_console_logging
from windtunnel.run.normalization import run_config_id
from windtunnel.run.run_config_file import load_run_config
from windtunnel.run.runner import CompletedRun, OnExistingRun, run

__all__ = [
    "CompletedRun",
    "DataRootSource",
    "OnExistingRun",
    "ResolvedDataRoot",
    "RunError",
    "configure_console_logging",
    "load_run_config",
    "resolve_data_root",
    "run",
    "run_config_id",
]
