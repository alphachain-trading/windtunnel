"""The QuantStats HTML report of one stored run result (ADR 0006, Reports; #177).

The report reads the current `equity_curve` through Analysis's public reader and hands
its daily returns to `quantstats.reports.html`, with no benchmark and a risk-free rate of
0, both passed explicitly. A `Decimal` becomes a `float` only in `_float_series`; returns are
never recomputed from equity.

Importing this module leaves the caller's matplotlib as it was (#234), a backend the caller
has not chosen included (#341). QuantStats applies
its style (a seaborn theme, the font family `Arial`) to `matplotlib.rcParams` once, at
import, and registers pandas's converters in `matplotlib.units.registry`. The import runs
inside `matplotlib.rc_context()`, which restores the rcParams; the style it set is kept and
applied to each report only, and the registry entries the import changed to a pandas
converter are put back. If a caller imports QuantStats before `windtunnel.report`, the
captured style is the caller's rcParams at that moment, which QuantStats has already
changed to its style; it differs only if the caller set own values between the two imports
(D7 on #234). The registry is then already right: the pandas converters are in it before
the import, so nothing is restored.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

import matplotlib
import matplotlib.category  # registers matplotlib's converters before the snapshot
import matplotlib.dates  # registers matplotlib's converters before the snapshot
import matplotlib.units
import pandas as pd

from windtunnel.analysis import EquityCurveRow, initial_capital, read_equity_curve
from windtunnel.persistence import read_run_result
from windtunnel.report.errors import ReportError

REPORTS_DIR: Final = "reports"
REPORT_FILE: Final = "quantstats.html"
_FONT_LOGGER: Final = "matplotlib.font_manager"
_PANDAS_CONVERTER_MODULE: Final = "pandas.plotting"


def _restore_pandas_converters(before: dict[type, Any]) -> None:
    """Put back each `matplotlib.units.registry` entry that now holds a pandas converter
    and differs from `before`: the previous entry returns, an entry that did not exist is
    removed. Entries matplotlib added itself (its category converters) stay."""
    registry = matplotlib.units.registry
    for key, converter in list(registry.items()):
        if type(converter).__module__.startswith(_PANDAS_CONVERTER_MODULE) and (
            before.get(key) is not converter
        ):
            if key in before:
                registry[key] = before[key]
            else:
                del registry[key]


# matplotlib registers its date converters on `matplotlib.dates` and the category ones on
# `matplotlib.category`, as any import of pyplot does; they are in the snapshot, so the
# restore returns them instead of deleting the keys that pandas replaces (D9 on #234).
_UNITS_BEFORE: Final = dict(matplotlib.units.registry)
with matplotlib.rc_context():
    import quantstats

    # `copy()` reads the raw values; `rcParams.items()` would resolve the caller's auto
    # backend at `__getitem__("backend")`, before the filter (#341).
    _QUANTSTATS_STYLE: Final[dict[str, Any]] = {
        k: v for k, v in matplotlib.rcParams.copy().items() if k != "backend"
    }
_restore_pandas_converters(_UNITS_BEFORE)


class _OncePerMessage(logging.Filter):
    """Passes a `findfont:` record the first time its message is seen and drops its
    repeats; every other record passes."""

    def __init__(self) -> None:
        super().__init__()
        self._seen: set[str] = set()

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if not message.startswith("findfont:"):
            return True
        if message in self._seen:
            return False
        self._seen.add(message)
        return True


@contextmanager
def _findfont_once() -> Iterator[None]:
    """Each distinct `findfont:` message of matplotlib's font manager is logged once while
    the context is active (D3 on #234); the filter is removed afterwards, also on error."""
    logger = logging.getLogger(_FONT_LOGGER)
    once = _OncePerMessage()
    logger.addFilter(once)
    try:
        yield
    finally:
        logger.removeFilter(once)


def write_report(run_dir: Path) -> Path:
    """Write the QuantStats HTML report of the stored run in `run_dir` and return its path,
    `<run dir>/reports/quantstats.html`.

    A missing or stale `equity_curve` fails in Analysis's reader. A run whose equity falls
    to or below zero, shown by a null return or a return of -1 or less, is refused with
    `ReportError` before QuantStats is called. The report is written to a temporary file
    in `reports/` and moved into place with `os.replace` (through `Path.replace`), so
    writing again replaces it; it is outside the run result, the artifacts and the
    fingerprint, and its bytes are not deterministic. The report never runs on the run
    path.

    The report is drawn with matplotlib's non-interactive Agg backend, so no GUI toolkit is
    involved; the caller's matplotlib backend is active again afterwards, also when
    QuantStats raises, and so is the caller's rcParam `backend_fallback`, which
    `matplotlib.use` sets to False (#241). A caller that has chosen no backend gets the one
    matplotlib picks for the first plot (D1 on #186). It is drawn in QuantStats's style, under
    `matplotlib.rc_context`, so the caller's rcParams are the same afterwards (#234).
    QuantStats asks for the font `Arial`; where it is missing, each distinct `findfont:`
    message of matplotlib's font manager is logged once per call, not once per text.

    The QuantStats template links a favicon on `qtpylib.io`, which a browser fetches when
    the report is opened; writing the report opens no network connection.
    """
    rows = read_equity_curve(run_dir)
    stored = read_run_result(run_dir)
    returns = _checked_returns(run_dir, rows, initial_capital(stored, run_dir))
    reports = run_dir / REPORTS_DIR
    reports.mkdir(exist_ok=True)
    target = reports / REPORT_FILE
    temporary = reports / f".tmp-{uuid.uuid4().hex}.html"
    previous = matplotlib.get_backend()
    fallback = matplotlib.rcParams["backend_fallback"]
    matplotlib.use("Agg")
    try:
        with (
            matplotlib.rc_context(_QUANTSTATS_STYLE),  # type: ignore[arg-type]  # stubs type the keys as literals
            _findfont_once(),
        ):
            quantstats.reports.html(  # type: ignore[no-untyped-call]  # html has no annotations
                _float_series(rows, returns),
                benchmark=None,
                rf=0.0,
                title=f"Run {stored.run_id}",
                output=str(temporary),
            )
    finally:
        matplotlib.use(previous)
        matplotlib.rcParams["backend_fallback"] = fallback  # `use` sets it to False (#241)
    temporary.replace(target)  # os.replace: atomic within reports/
    return target


def _checked_returns(
    run_dir: Path, rows: tuple[EquityCurveRow, ...], capital: Decimal
) -> tuple[Decimal, ...]:
    """The daily returns of `rows`; fails on the first session whose return is null or -1
    or less (D3 on #177)."""
    refusal = f"{run_dir}: the report refuses a run whose equity falls to or below zero"
    returns: list[Decimal] = []
    for row in rows:
        if row.daily_return is None:
            # Only the first session can hold the first refused return as a null one: a
            # later null follows a session whose equity is <= 0, which is already refused.
            raise ReportError(f"{refusal}: session {row.session}, initial capital {capital}")
        if row.daily_return <= -1:
            raise ReportError(f"{refusal}: session {row.session}, equity {row.equity}")
        returns.append(row.daily_return)
    return tuple(returns)


def _float_series(
    rows: tuple[EquityCurveRow, ...], returns: tuple[Decimal, ...]
) -> pd.Series[float]:
    """The float boundary: `float` of each checked return, indexed by the sessions of
    `rows` as timestamps."""
    return pd.Series(
        [float(r) for r in returns],
        index=pd.DatetimeIndex([pd.Timestamp(row.session) for row in rows]),
        dtype="float64",
    )
