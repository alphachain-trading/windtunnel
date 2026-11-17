"""`windtunnel.run`, ADR 0008 row "Run".

See docs/adr/0008-architecture.md
"""

from windtunnel.run.logs import configure_console_logging
from windtunnel.run.run import CompletedRun, RunError, run

__all__ = ["CompletedRun", "RunError", "configure_console_logging", "run"]
