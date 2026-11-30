"""The exits of the strategy library (glossary: Exit, Time stop, Cooldown; #193; D3, D4, D5
on #189), plain library code a strategy calls (ADR 0005); not a component path.

A strategy's parameter `exits` is an array of exit specs; an empty array is an explicit
value, not a default (D3 on #189). A spec is a table with `kind` and that kind's keys,
all required. A new exit is a new kind, not a new key. The one kind so far:

- `kind = "time_stop"`: `sessions`, an int ≥ 1, and `cooldown`, `"none"` or
  `"until_refit"` (D4 on #189).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from windtunnel.kernel import ParamValue, check_param_keys, int_param

_TIME_STOP: Final = "time_stop"
_TIME_STOP_KEYS: Final = frozenset({"kind", "sessions", "cooldown"})


class Cooldown(StrEnum):
    """What a strategy waits for after an exit before it enters again (D4 on #189)."""

    # A new entry once the intent book shows no active intent (D4 on #161).
    NONE = "none"
    # In addition, a fitted state whose refit session is after the exit's decision session.
    UNTIL_REFIT = "until_refit"


@dataclass(frozen=True, slots=True)
class TimeStop:
    """A time stop (glossary): closes an intent held `sessions` sessions, then `cooldown`."""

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
                raise ValueError(f"a second spec of kind {_TIME_STOP!r}")
        except ValueError as error:
            raise ValueError(f"exits[{i}]: {error}") from None
        specs.append(parsed)
    return tuple(specs)


def _time_stop(spec: ParamValue) -> TimeStop:
    if not isinstance(spec, Mapping):
        raise ValueError(f"an exit spec must be a table, got {spec!r}")
    kind = spec.get("kind")
    if kind != _TIME_STOP:
        raise ValueError(f"kind must be one of {[_TIME_STOP]}, got {kind!r}")
    check_param_keys(spec, _TIME_STOP_KEYS)
    sessions = int_param(spec["sessions"], "sessions")
    if sessions < 1:
        raise ValueError(f"sessions must be >= 1, got {sessions!r}")
    cooldown = spec["cooldown"]
    if not isinstance(cooldown, str) or cooldown not in set(Cooldown):
        raise ValueError(f"cooldown must be one of {[str(c) for c in Cooldown]}, got {cooldown!r}")
    return TimeStop(sessions, Cooldown(cooldown))
