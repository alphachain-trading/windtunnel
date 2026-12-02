"""The parameter groups of the strategy library (#213; D1 on #212), plain library code a
strategy calls (ADR 0005); not a component path.

A parameter group is a strategy parameter that is a table configuring one estimation
step: `kind` names the estimator, and the table holds exactly that kind's keys, all
required (D1 on #212), as an exit spec does (module `exits`). This module checks the
shared part: the table, `kind` and the keys, and prefixes every message raised inside the
group with `<group>: `. The values are checked by the group's own parser, which lives
with its estimation step.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Set

from windtunnel.kernel import ParamValue, check_param_keys


def group_param[T](
    value: ParamValue,
    group: str,
    kinds: Mapping[str, Set[str]],
    parse: Callable[[Mapping[str, ParamValue]], T],
) -> T:
    """The parameter group `group` parsed by `parse`, after the shared checks.

    `kinds` maps each accepted kind to its keys, `kind` included, in the order the message
    lists them. Refuses with a `ValueError` a value that is not a table, then a `kind` not
    in `kinds`, then keys other than exactly that kind's; `parse` checks the values and
    raises a `ValueError` for a refused one. Every message but the table check's is
    prefixed with `<group>: `.
    """
    if not isinstance(value, Mapping):
        raise ValueError(f"{group} must be a table, got {value!r}")
    try:
        kind = value.get("kind")
        # A str check first: a table as `kind` is not hashable.
        keys = kinds.get(kind) if isinstance(kind, str) else None
        if keys is None:
            raise ValueError(f"kind must be one of {list(kinds)}, got {kind!r}")
        check_param_keys(value, keys)
        return parse(value)
    except ValueError as error:
        raise ValueError(f"{group}: {error}") from None
