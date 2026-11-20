"""Evaluating the refit schedule (ADR 0001, Refit schedule; ADR 0008, Engine row)."""

from __future__ import annotations

from collections.abc import Callable, Hashable, Sequence
from itertools import pairwise

from windtunnel.kernel import RefitSchedule, Session


def _iso_week(session: Session) -> Hashable:
    iso = session.isocalendar()
    return iso.year, iso.week


def _month(session: Session) -> Hashable:
    return session.year, session.month


def refit_sessions(schedule: RefitSchedule, calendar: Sequence[Session]) -> frozenset[Session]:
    """The sessions of `calendar` the refit schedule picks.

    `calendar` is the snapshot's whole calendar, strictly ascending, not the calendar
    limited by the run's period: a refit session is a property of the session; the
    period only selects the refit sessions on which the refit is called (#56).

    - `never`: no session.
    - `every_session`: every session.
    - `last_session_of_iso_week` (`last_session_of_month`): a session whose next session
      in the calendar lies in a different ISO week (month). A session without a next
      session, the last session of the calendar, is never picked: the snapshot's calendar
      ends with its snapshot request (ADR 0002), so it cannot tell.
    """
    sessions = tuple(calendar)
    for earlier, later in pairwise(sessions):
        if not earlier < later:
            raise ValueError(f"calendar is not strictly ascending at {earlier}, {later}")
    if schedule is RefitSchedule.NEVER:
        return frozenset()
    if schedule is RefitSchedule.EVERY_SESSION:
        return frozenset(sessions)
    period: Callable[[Session], Hashable]
    if schedule is RefitSchedule.LAST_SESSION_OF_ISO_WEEK:
        period = _iso_week
    elif schedule is RefitSchedule.LAST_SESSION_OF_MONTH:
        period = _month
    else:
        raise ValueError(f"unknown refit schedule {schedule!r}")
    return frozenset(
        session for session, following in pairwise(sessions) if period(session) != period(following)
    )
