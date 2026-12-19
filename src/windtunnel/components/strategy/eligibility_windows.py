"""The eligibility windows of the strategy library (glossary: Eligibility window; #395; D1.2,
D2, D3.1, D3.2 and D3.6 on #390), plain library code a strategy calls (ADR 0005); not a
component path.

A strategy's parameter `eligibility_windows` is a table with exactly the keys
`first_sessions` and `last_sessions`, each a table from an eligible instrument's ID to a
`datetime.date`; `{}` is the explicit value for an end that is not narrowed (ADR 0004: no
defaults; as `exits = []`). An instrument missing from a table keeps the glossary's default
for that end: its window starts at its first bar, and has no end.

The window of an instrument i runs from F_i to L_i, both included, compared by date, so a
first or last session that is not a calendar session works:
- F_i is the later of the first session set for i and the session of its first bar in the data
  view; with no bar yet, F_i does not exist and every session is outside the window.
- L_i is the last session set for i; without one the window has no end.

There is no check against the snapshot or the calendar (D3.2 on #390): a window beyond the
data has no effect where there is no data, and a session without a bar inside the window stays
missing data (D3.1). The effective windows are derived data and not stored (D2 rule 2 on #390).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Final

import numpy as np
from numpy.typing import NDArray

from windtunnel.kernel import Instrument, ParamValue, Session, check_param_keys

_FIRST: Final = "first_sessions"
_LAST: Final = "last_sessions"
_KEYS: Final = frozenset({_FIRST, _LAST})
_NAME: Final = "eligibility_windows"


@dataclass(frozen=True, slots=True)
class EligibilityWindows:
    """The eligibility windows set in the parameters: per eligible instrument ID its first
    and its last session, for the instruments that have one. `eligible` are the strategy's
    eligible instruments, in the configured order: the columns of every matrix below."""

    eligible: tuple[str, ...]
    first_sessions: Mapping[str, Session]
    last_sessions: Mapping[str, Session]

    def normalized(self) -> Mapping[str, ParamValue]:
        """The parameter in its normalized form: both tables, keyed by instrument ID in sorted
        order (ADR 0004: equal normalized parameters, equal results)."""
        return {
            _FIRST: dict(sorted(self.first_sessions.items())),
            _LAST: dict(sorted(self.last_sessions.items())),
        }

    def first_sessions_of(
        self,
        has_bar: NDArray[np.bool_],
        sessions: Sequence[Session],
    ) -> tuple[Session | None, ...]:
        """F_i of each eligible instrument (None if it has no bar yet): the later of its first
        session set and the session of its first bar. `has_bar` has one row per session and
        one column per eligible instrument, True where the instrument has a close > 0."""
        first: list[Session | None] = []
        for column, instrument in enumerate(self.eligible):
            rows = np.flatnonzero(has_bar[:, column])
            if len(rows) == 0:
                first.append(None)
                continue
            first_bar = sessions[int(rows[0])]
            first.append(max(first_bar, self.first_sessions.get(instrument, first_bar)))
        return tuple(first)

    def in_window(
        self,
        first_sessions: Sequence[Session | None],
        sessions: Sequence[Session],
    ) -> NDArray[np.bool_]:
        """Per session (rows) and eligible instrument (columns) whether the session is inside
        the instrument's window: F_i <= session <= L_i, with `first_sessions` the F_i
        (`first_sessions_of`); False everywhere for an instrument with no F_i."""
        dates = np.array(sessions, dtype="datetime64[D]")
        inside = np.zeros((len(sessions), len(self.eligible)), dtype=np.bool_)
        for column, (first, instrument) in enumerate(
            zip(first_sessions, self.eligible, strict=True)
        ):
            if first is None:
                continue
            column_inside = dates >= np.datetime64(first)
            last = self.last_sessions.get(instrument)
            if last is not None:
                column_inside &= dates <= np.datetime64(last)
            inside[:, column] = column_inside
        return inside

    def participants(
        self,
        first_sessions: Sequence[Session | None],
        window_start: Session,
        refit_session: Session,
    ) -> tuple[int, ...]:
        """The eligible instruments (as indices into `eligible`, the configured order) that
        take part in a refit: those whose window covers the factor window, F_i <=
        `window_start` (the first session the refit takes), and has not ended, `refit_session`
        <= L_i (#395)."""
        taking_part: list[int] = []
        for column, (first, instrument) in enumerate(
            zip(first_sessions, self.eligible, strict=True)
        ):
            last = self.last_sessions.get(instrument)
            if (
                first is not None
                and first <= window_start
                and (last is None or refit_session <= last)
            ):
                taking_part.append(column)
        return tuple(taking_part)

    def ended(self, session: Session) -> frozenset[Instrument]:
        """The instruments whose last session is at or before `session`: their intents close
        at the first decision session from then on, and nothing opens on them."""
        return frozenset(
            Instrument(instrument)
            for instrument, last in self.last_sessions.items()
            if last <= session
        )


def eligibility_windows_param(value: ParamValue, eligible: Sequence[str]) -> EligibilityWindows:
    """The parameter `eligibility_windows`: a table with exactly `first_sessions` and
    `last_sessions`, each a table from an ID in `eligible` to a `datetime.date`; where an
    instrument has both, first <= last. Refuses anything else with a `ValueError`."""
    if not isinstance(value, Mapping):
        raise ValueError(f"{_NAME} must be a table, got {value!r}")
    try:
        check_param_keys(value, _KEYS)
        first = _sessions(value[_FIRST], _FIRST, eligible)
        last = _sessions(value[_LAST], _LAST, eligible)
        for instrument in sorted(first.keys() & last.keys()):
            if first[instrument] > last[instrument]:
                raise ValueError(
                    f"{instrument!r} must have first <= last session, got "
                    f"{first[instrument].isoformat()} > {last[instrument].isoformat()}"
                )
    except ValueError as error:
        raise ValueError(f"{_NAME}: {error}") from None
    return EligibilityWindows(tuple(eligible), first, last)


def _sessions(value: ParamValue, name: str, eligible: Sequence[str]) -> dict[str, Session]:
    """A table from an eligible instrument's ID to a session (`datetime.date`)."""
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a table, got {value!r}")
    sessions: dict[str, Session] = {}
    for instrument, day in value.items():
        if instrument not in eligible:
            raise ValueError(
                f"{name}: {instrument!r} is not an eligible instrument (one of {list(eligible)})"
            )
        if not isinstance(day, date):
            raise ValueError(f"{name}: {instrument!r} must be a datetime.date, got {day!r}")
        sessions[instrument] = Session(day)
    return sessions
