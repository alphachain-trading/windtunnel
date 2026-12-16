"""The exits of the strategy library (glossary: Exit, Time stop, Cooldown; #193; D3, D4, D5
on #189), plain library code a strategy calls (ADR 0005); not a component path.

A strategy's parameter `exits` is an array of exit specs; an empty array is an explicit
value, not a default (D3 on #189). A spec is a table with `kind` and that kind's keys,
all required. A new exit is a new kind, not a new key. The one kind so far:

- `kind = "time_stop"`: `sessions`, an int ≥ 1, and `cooldown`, `"none"` or
  `"until_refit"` (D4 on #189).

An exit is a pure function from an intent's `open` decision session and the current
state to "close or not" plus a reason (D5 on #189): here the exit spec that fired, whose
cooldown the strategy applies and whose kind is the exit reason of its `close` (#224).

The holding length of an intent at a decision is the number of calendar sessions from
the intent's `open` decision session to that decision (D8 on #189). The strategy sees
the fills of a decision at the next one under every fill convention (ADR 0001, Step
order), so a time stop's `close` fills exactly `sessions` sessions after the `open`
filled when both fill slots have prices.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar, Final

from windtunnel.kernel import ParamValue, Session, check_param_keys, int_param

_TIME_STOP_KEYS: Final = frozenset({"kind", "sessions", "cooldown"})


class Cooldown(StrEnum):
    """What a strategy waits for after an exit before it enters again (D4 on #189)."""

    # A new entry once the intent book shows no active intent on the pair (D4 on #161; #319).
    NONE = "none"
    # In addition, a fitted state whose refit session is after the exit's decision session.
    UNTIL_REFIT = "until_refit"


@dataclass(frozen=True, slots=True)
class TimeStop:
    """A time stop (glossary): closes an intent held `sessions` sessions, then `cooldown`.

    `kind` is the spec's kind in the parameter `exits` and the exit reason of its `close`.
    """

    kind: ClassVar[str] = "time_stop"

    sessions: int
    cooldown: Cooldown


def exit_specs(value: ParamValue) -> tuple[TimeStop, ...]:
    """The exit specs of the parameter `exits`, in array order.

    Refuses with a `ValueError` a value that is not an array of tables, an unknown kind,
    an unknown or missing key, `sessions` < 1, an unknown cooldown and a second spec of a
    kind.
    """
    if not isinstance(value, tuple):
        raise ValueError(f"exits must be an array of exit specs, got {value!r}")
    specs: list[TimeStop] = []
    for i, spec in enumerate(value):
        try:
            parsed = _time_stop(spec)
            if specs:
                raise ValueError(f"a second spec of kind {TimeStop.kind!r}")
        except ValueError as error:
            raise ValueError(f"exits[{i}]: {error}") from None
        specs.append(parsed)
    return tuple(specs)


def _time_stop(spec: ParamValue) -> TimeStop:
    if not isinstance(spec, Mapping):
        raise ValueError(f"an exit spec must be a table, got {spec!r}")
    kind = spec.get("kind")
    if kind != TimeStop.kind:
        raise ValueError(f"kind must be one of {[TimeStop.kind]}, got {kind!r}")
    check_param_keys(spec, _TIME_STOP_KEYS)
    sessions = int_param(spec["sessions"], "sessions")
    if sessions < 1:
        raise ValueError(f"sessions must be >= 1, got {sessions!r}")
    cooldown = spec["cooldown"]
    if not isinstance(cooldown, str) or cooldown not in set(Cooldown):
        raise ValueError(f"cooldown must be one of {[str(c) for c in Cooldown]}, got {cooldown!r}")
    return TimeStop(sessions, Cooldown(cooldown))


def holding_length(sessions: Sequence[Session], open_session: Session) -> int:
    """The holding length at the decision session, the last of the calendar `sessions`,
    of an intent whose `open` was decided on `open_session`."""
    return len(sessions) - 1 - sessions.index(open_session)


def first_exit(
    specs: Sequence[TimeStop], open_session: Session, sessions: Sequence[Session]
) -> TimeStop | None:
    """The first exit spec in array order that fires at the decision session, the last
    of the calendar `sessions`, for an intent whose `open` was decided on `open_session`;
    None if none fires. A time stop fires once the holding length reaches `sessions`."""
    held = holding_length(sessions, open_session)
    return next((spec for spec in specs if held >= spec.sessions), None)
