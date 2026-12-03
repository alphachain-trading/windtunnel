"""The QuantStats HTML report of one stored run result (ADR 0006, Reports; #177).

The report reads the current `equity_curve` through Analysis's public reader and hands
its daily returns to `quantstats.reports.html`, with no benchmark and a risk-free rate of
0, both passed explicitly. A `Decimal` becomes a `float` only in `_float_series`; returns are
never recomputed from equity.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from pathlib import Path
from typing import Final

import matplotlib
import pandas as pd
import quantstats

from windtunnel.analysis import EquityCurveRow, initial_capital, read_equity_curve
from windtunnel.persistence import read_run_result
from windtunnel.report.errors import ReportError

REPORTS_DIR: Final = "reports"
REPORT_FILE: Final = "quantstats.html"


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
    QuantStats raises.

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
    matplotlib.use("Agg")
    try:
        quantstats.reports.html(  # type: ignore[no-untyped-call]  # html has no annotations
            _float_series(rows, returns),
            benchmark=None,
            rf=0.0,
            title=f"Run {stored.run_id}",
            output=str(temporary),
        )
    finally:
        matplotlib.use(previous)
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
