"""`windtunnel.run`, ADR 0008 row "Run".

See docs/adr/0008-architecture.md
"""

from windtunnel.run.run import CompletedRun, RunError, run

__all__ = ["CompletedRun", "RunError", "run"]
