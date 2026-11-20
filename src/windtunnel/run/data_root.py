"""Resolution of the data root (ADR 0002, Data root; #86).

Public API, so Run, a later CLI, scripts and demos resolve the data root the same way:
an explicit argument, then `WINDTUNNEL_DATA`, then the platform's user data directory
from `platformdirs`. Only the default is created; an explicit data root that does not
exist fails fast.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

import platformdirs

from windtunnel.run.errors import RunError

DATA_ROOT_VARIABLE: Final = "WINDTUNNEL_DATA"
APP_NAME: Final = "windtunnel"

# The fixed subdirectories of every data root (ADR 0002, Data root).
SNAPSHOTS_DIR: Final = "snapshots"
RUNS_DIR: Final = "runs"
LOGS_DIR: Final = "logs"
DOWNLOAD_CACHE_DIR: Final = "download_cache"


class DataRootSource(StrEnum):
    """Where a resolved data root came from; the value is the text Run logs."""

    ARGUMENT = "argument"
    VARIABLE = f"from {DATA_ROOT_VARIABLE}"
    DEFAULT = f"default; {DATA_ROOT_VARIABLE} not set"


@dataclass(frozen=True, slots=True)
class ResolvedDataRoot:
    """A data root and its source; `str()` gives e.g. `/x/windtunnel (argument)`.

    The layout of the data root is public, so Run, scripts and demos use the same paths.
    The subdirectories are not created here.
    """

    path: Path
    source: DataRootSource

    @property
    def snapshot_store(self) -> Path:
        """The snapshot store, `<data root>/snapshots/`."""
        return self.path / SNAPSHOTS_DIR

    @property
    def runs_dir(self) -> Path:
        """The run result base directory, `<data root>/runs/` (ADR 0004)."""
        return self.path / RUNS_DIR

    @property
    def logs_dir(self) -> Path:
        """The directory of the per-run log files, `<data root>/logs/`."""
        return self.path / LOGS_DIR

    @property
    def download_cache(self) -> Path:
        """The download cache, `<data root>/download_cache/`; never read by a run."""
        return self.path / DOWNLOAD_CACHE_DIR

    def __str__(self) -> str:
        return f"{self.path} ({self.source})"


def resolve_data_root(data_root: Path | None = None) -> ResolvedDataRoot:
    """Resolve the data root: `data_root`, then `WINDTUNNEL_DATA`, then the default.

    An empty `WINDTUNNEL_DATA` counts as not set. The default, the platform's user data
    directory (Linux: `$XDG_DATA_HOME/windtunnel`), is created on first use. An explicit
    data root (argument or variable) that does not exist raises `RunError` naming its
    source.
    """
    if data_root is not None:
        resolved = ResolvedDataRoot(Path(data_root), DataRootSource.ARGUMENT)
    elif value := os.environ.get(DATA_ROOT_VARIABLE):
        resolved = ResolvedDataRoot(Path(value), DataRootSource.VARIABLE)
    else:
        path = platformdirs.user_data_path(APP_NAME, appauthor=False)
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise RunError(f"cannot create the default data root {path}: {error}") from error
        return ResolvedDataRoot(path, DataRootSource.DEFAULT)
    if not resolved.path.is_dir():
        raise RunError(f"data root {resolved} does not exist")
    return resolved
