"""Logging for runs (#83): the run ID on every record, the run log, console output.

windtunnel modules only call `logging.getLogger(__name__)`; handlers live here. Every
record carries the run ID of the run that emitted it (a contextvar, `-` outside a run).
Logging never affects the run result.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Final

LOGGER_NAME: Final = "windtunnel"
NO_RUN: Final = "-"
FORMAT: Final = "%(run_id)s %(asctime)s %(levelname)s %(name)s: %(message)s"

_run_id: ContextVar[str] = ContextVar("windtunnel_run_id", default=NO_RUN)


class _RunIdFilter(logging.Filter):
    """Sets `record.run_id` from the context the record was emitted in."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.run_id = _run_id.get()
        return True


class _OwnRunFilter(_RunIdFilter):
    """Accepts only records emitted within one run."""

    def __init__(self, run_id: str) -> None:
        super().__init__()
        self._own = run_id

    def filter(self, record: logging.LogRecord) -> bool:
        super().filter(record)
        return _run_id.get() == self._own


class _NoTracebackFormatter(logging.Formatter):
    """Formats a record without its traceback or stack.

    The record is shared with other handlers, so the cached traceback text is hidden
    only while this formatter runs and restored afterwards.
    """

    def format(self, record: logging.LogRecord) -> str:
        saved = record.exc_info, record.exc_text, record.stack_info
        record.exc_info, record.exc_text, record.stack_info = None, None, None
        try:
            return super().format(record)
        finally:
            record.exc_info, record.exc_text, record.stack_info = saved


class _ConsoleHandler(logging.StreamHandler):  # type: ignore[type-arg]  # stream type unused
    """Marks the handler `configure_console_logging` installs, so it is replaced, not added."""


def configure_console_logging(level: int = logging.INFO) -> None:
    """Print windtunnel's log records to stderr, each line starting with the run ID.

    Records are printed without tracebacks: a failed run prints `run failed: <message>`
    here, its traceback once through the exception that reaches the caller, and the run
    log keeps the full traceback.

    For callers (an example script, later a CLI); windtunnel never calls it. Calling it
    again replaces the handler. If the `windtunnel` logger's level is unset it becomes
    the lower of `level` and INFO, so the run log keeps its INFO lines when the console
    is quieter; only the console handler filters at `level`. An explicit level is
    respected. The logger still propagates: a root handler
    of the caller (e.g. from `logging.basicConfig()`) also receives windtunnel's INFO
    lines.
    """
    logger = logging.getLogger(LOGGER_NAME)
    for handler in [h for h in logger.handlers if isinstance(h, _ConsoleHandler)]:
        logger.removeHandler(handler)
    handler = _ConsoleHandler()
    handler.setLevel(level)
    handler.addFilter(_RunIdFilter())
    handler.setFormatter(_NoTracebackFormatter(FORMAT))
    logger.addHandler(handler)
    if logger.level == logging.NOTSET:
        logger.setLevel(min(level, logging.INFO))


@contextmanager
def run_logging(run_id: str, log_file: Path | None) -> Iterator[None]:
    """Tag records with `run_id` and, if `log_file` is set, write the run log to it.

    The file handler accepts only this run's records and is removed on exit, also when
    the run fails; the file is kept. An unset `windtunnel` logger level is lowered to
    INFO so the session summaries reach the file; an explicit level is respected.
    """
    token = _run_id.set(run_id)
    logger = logging.getLogger(LOGGER_NAME)
    handler: logging.FileHandler | None = None
    try:
        if log_file is not None:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            handler = logging.FileHandler(log_file, encoding="utf-8")
            handler.addFilter(_OwnRunFilter(run_id))
            handler.setFormatter(logging.Formatter(FORMAT))
            if logger.level == logging.NOTSET:
                logger.setLevel(logging.INFO)
            logger.addHandler(handler)
        yield
    finally:
        if handler is not None:
            logger.removeHandler(handler)
            handler.close()
        _run_id.reset(token)
