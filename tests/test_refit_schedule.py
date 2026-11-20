"""Evaluating the refit schedule (#56; ADR 0001, Refit schedule).

`refit_sessions` is a pure function every backend adapter calls (ADR 0008), so it is
tested here directly; the calls of `refit` it drives are tested through Run in
tests/test_refit.py. Calendars are weekdays without the named NYSE holidays; every
expected set is derived by hand from a wall calendar.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from windtunnel.engine import refit_sessions
from windtunnel.kernel import RefitSchedule, Session

NEVER = RefitSchedule.NEVER
EVERY = RefitSchedule.EVERY_SESSION
WEEK = RefitSchedule.LAST_SESSION_OF_ISO_WEEK
MONTH = RefitSchedule.LAST_SESSION_OF_MONTH


def s(year: int, month: int, day: int) -> Session:
    return Session(date(year, month, day))


def weekdays(first: Session, last: Session, *holidays: Session) -> tuple[Session, ...]:
    """The weekdays from `first` to `last`, inclusive, without `holidays`."""
    days = (first + timedelta(days=n) for n in range((last - first).days + 1))
    return tuple(Session(d) for d in days if d.weekday() < 5 and d not in holidays)


# Good Friday 2026-04-03 is a holiday; its week ends on Thursday.
HOLIDAY_WEEK = weekdays(s(2026, 3, 23), s(2026, 4, 13), s(2026, 4, 3))
# Memorial Day 2027 is Monday 2027-05-31, the last weekday of May.
MONTH_END_HOLIDAY = weekdays(s(2027, 5, 24), s(2027, 6, 2), s(2027, 5, 31))
# Wednesday 2025-12-31 lies in ISO week 1 of 2026 (2025-12-29 to 2026-01-04).
ISO_YEAR_CHANGE = weekdays(s(2025, 12, 22), s(2026, 1, 5), s(2025, 12, 25), s(2026, 1, 1))
# 2026 has ISO week 53 (2026-12-28 to 2027-01-03).
ISO_WEEK_53 = weekdays(s(2026, 12, 21), s(2027, 1, 11), s(2026, 12, 25), s(2027, 1, 1))


@pytest.mark.parametrize(
    ("schedule", "calendar", "expected"),
    [
        pytest.param(
            WEEK,
            HOLIDAY_WEEK,
            {s(2026, 3, 27), s(2026, 4, 2), s(2026, 4, 10)},
            id="holiday-week",
        ),
        pytest.param(MONTH, MONTH_END_HOLIDAY, {s(2027, 5, 28)}, id="month-end-on-holiday"),
        pytest.param(WEEK, MONTH_END_HOLIDAY, {s(2027, 5, 28)}, id="month-end-on-holiday-week"),
        pytest.param(
            WEEK, ISO_YEAR_CHANGE, {s(2025, 12, 26), s(2026, 1, 2)}, id="iso-year-change-week"
        ),
        pytest.param(MONTH, ISO_YEAR_CHANGE, {s(2025, 12, 31)}, id="iso-year-change-month"),
        pytest.param(
            WEEK,
            ISO_WEEK_53,
            {s(2026, 12, 24), s(2026, 12, 31), s(2027, 1, 8)},
            id="iso-week-53",
        ),
        pytest.param(MONTH, ISO_WEEK_53, {s(2026, 12, 31)}, id="iso-week-53-month"),
        pytest.param(NEVER, ISO_YEAR_CHANGE, set(), id="never"),
        pytest.param(EVERY, ISO_YEAR_CHANGE, set(ISO_YEAR_CHANGE), id="every-session"),
    ],
)
def test_refit_sessions(
    schedule: RefitSchedule, calendar: tuple[Session, ...], expected: set[Session]
) -> None:
    assert refit_sessions(schedule, calendar) == expected


def test_every_session_picks_all_nine_sessions_including_the_last() -> None:
    # 2025-12-22, 23, 24, 26, 29, 30, 31, 2026-01-02, 05.
    picked = refit_sessions(EVERY, ISO_YEAR_CHANGE)
    assert len(picked) == 9
    assert s(2026, 1, 5) in picked


def test_the_last_session_of_the_calendar_ending_on_a_friday_is_not_picked() -> None:
    calendar = weekdays(s(2026, 3, 2), s(2026, 3, 13))
    assert refit_sessions(WEEK, calendar) == {s(2026, 3, 6)}


@pytest.mark.parametrize("schedule", [WEEK, MONTH])
def test_a_calendar_ending_on_a_monday_that_opens_a_new_month(schedule: RefitSchedule) -> None:
    # Tuesday 2026-05-26 to Monday 2026-06-01: Friday 05-29 is picked because 06-01
    # follows it; 06-01 is the last session of the calendar and is not picked, so the
    # two consecutive sessions 05-29 and 06-01 are never both refit sessions.
    calendar = weekdays(s(2026, 5, 26), s(2026, 6, 1))
    assert refit_sessions(schedule, calendar) == {s(2026, 5, 29)}


@pytest.mark.parametrize(
    ("schedule", "expected"),
    [(WEEK, set()), (MONTH, set()), (NEVER, set()), (EVERY, {s(2026, 3, 2)})],
)
def test_a_single_session_calendar(schedule: RefitSchedule, expected: set[Session]) -> None:
    assert refit_sessions(schedule, (s(2026, 3, 2),)) == expected


@pytest.mark.parametrize(
    "calendar",
    [
        (s(2026, 3, 3), s(2026, 3, 2)),
        (s(2026, 3, 2), s(2026, 3, 2)),
    ],
    ids=["unsorted", "duplicate"],
)
def test_a_calendar_that_is_not_strictly_ascending_fails(calendar: tuple[Session, ...]) -> None:
    with pytest.raises(ValueError, match="strictly ascending"):
        refit_sessions(WEEK, calendar)
