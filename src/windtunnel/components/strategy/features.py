"""The feature functions of the strategy library (glossary: Feature; ADR 0010; #296), plain
library code a strategy calls (ADR 0005); not a component path.

A feature function is pure and deterministic: its value depends only on its arguments. The
strategies compose them explicitly in `refit` and `decide`.

The total-return index is glossary: Total return; D3 on #19; #192.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import NewType

import numpy as np
from numpy.typing import NDArray

from windtunnel.kernel import Instrument, Session
from windtunnel.strategy_interface import BarField, DataView

FitId = NewType("FitId", str)


@dataclass(frozen=True, slots=True)
class Fit[P]:
    """A fit (glossary: Fit): the parameters estimated at one refit under one fit name,
    constant for its whole life. The fit name is the name of its parameter group, the
    refit session the session of the refit that adopted it."""

    fit_name: str
    refit_session: Session
    parameters: P

    @property
    def fit_id(self) -> FitId:
        """The fit ID (glossary: Fit ID): the fit name and the refit session, e.g.
        `factor_model-2026-03-31`; derived, never stored (ADR 0010)."""
        return FitId(f"{self.fit_name}-{self.refit_session.isoformat()}")


def total_return_index(view: DataView, instruments: Sequence[Instrument]) -> NDArray[np.float64]:
    """The total-return index of `instruments` (columns) over all sessions of the data
    view (rows), NaN where a session is invalid, i.e. the instrument has no close > 0.

    At the first valid session the index equals the close. For consecutive valid sessions
    p < t, index_t / index_p = (close_t + D) / close_p, where D is the cash per share of
    the instrument's dividends with ex-session in (p, t]: a dividend whose ex-session is
    invalid is credited at the next valid session, and one with ex-session at or before
    the first valid session is not credited.

    The index is computed as the close times a factor that changes only at sessions that
    credit a dividend (D1 on #192), so it equals the close exactly before the first
    credited dividend. It runs forward from the first valid session, so a session has the
    same value in every data view that contains it.
    """
    closes = view.bars(BarField.CLOSE, instruments)
    rows = {session: row for row, session in enumerate(view.sessions)}
    dividends = view.dividends()
    index = np.full(closes.shape, np.nan)
    for column, instrument in enumerate(instruments):
        valid = np.flatnonzero(closes[:, column] > 0)
        close = closes[valid, column]
        cash = np.zeros(len(valid))
        for event in dividends:
            if event.instrument != instrument:
                continue
            # The first valid session at or after the ex-session.
            k = int(np.searchsorted(valid, rows[event.ex_session]))
            if 0 < k < len(valid):
                cash[k] += event.cash_per_share
        # Without a dividend the ratio is exactly 1.0, so the factor does not drift.
        index[valid, column] = close * np.cumprod((close + cash) / close)
    return index


def valid_sessions(index: NDArray[np.float64]) -> NDArray[np.bool_]:
    """The validity mask of the rows of a total-return index: a session is valid if every
    column (leg and factor) has a close > 0 (D2 on #161; D11 on #19).

    The index is NaN where an instrument has no close, which compares as False, and with
    dividends >= 0 positive where it has one. Run refuses closes <= 0 before the first step
    (ADR 0002); the mask stays, because it also masks missing closes."""
    return np.asarray((index > 0).all(axis=1), dtype=np.bool_)


def log_total_return_index(
    index: NDArray[np.float64],
) -> tuple[NDArray[np.float64], NDArray[np.bool_]]:
    """The log of a total-return index, rows as given, NaN where a session is invalid, and
    the validity mask (`valid_sessions`).

    The log is taken only where valid, so a missing close raises no RuntimeWarning."""
    valid = valid_sessions(index)
    logs = np.full(index.shape, np.nan)
    np.log(index, out=logs, where=valid[:, None])
    return logs, valid


def log_returns(
    index: NDArray[np.float64], valid: NDArray[np.bool_]
) -> tuple[NDArray[np.float64], NDArray[np.intp]]:
    """The log returns log(index_t / index_p) between consecutive valid sessions p < t
    (D1 on #195), one row per return and one column per instrument, and the row of `index`
    each return ends at.

    `index` holds one row per session, `valid` the sessions to use. Over invalid sessions
    there is one multi-session return, one observation (D11 on #19). The log is taken only
    of valid rows, so an invalid row raises no RuntimeWarning.
    """
    rows = np.flatnonzero(valid)
    return np.log(index[rows[1:]] / index[rows[:-1]]), rows[1:]


def decay_weights(ages: NDArray[np.intp], half_life: int) -> NDArray[np.float64]:
    """The decay weights 0.5^(age / `half_life`) of returns of these ages in calendar
    sessions, from the end session of the return to the refit session (D4, D11 on #19). The
    rule `half_life` >= 1 is checked where the parameter is parsed."""
    weights: NDArray[np.float64] = 0.5 ** (ages / half_life)
    return weights


def equal_weights(n: int) -> NDArray[np.float64]:
    """The weight 1 for each of n returns (ordinary least squares)."""
    return np.ones(n)
