"""Run's preconditions on the snapshot (ADR 0002, Validation before the first step).

They run after the components are built, because `min_history` and
`required_instruments` belong to the strategy instance, and before the backend starts, so
they hold for every backend. A failed precondition raises `RunError` naming the check
and the values. Snapshot integrity and the snapshot schema version are verified by the
reader (ADR 0002, Immutability), and the ordering
`history_start <= period_start <= period_end` by `RunConfig`.

The calendar is the snapshot's sessions, so the dates being sessions of it also puts
`[history_start, period_end]` inside the snapshot (D7 on #54).
"""

from __future__ import annotations

from datetime import date
from typing import cast

from windtunnel.kernel import RunConfig
from windtunnel.run.errors import RunError
from windtunnel.snapshot import Snapshot
from windtunnel.strategy_interface import Strategy


def check_preconditions(config: RunConfig, snapshot: Snapshot, strategy: Strategy) -> None:
    """Fail with `RunError` unless the run config, the snapshot and the strategy fit."""
    sessions = cast("list[date]", snapshot.calendar.column("session").to_pylist())
    for name in ("history_start", "period_start", "period_end"):
        value = getattr(config, name)
        if value not in sessions:
            raise RunError(f"{name} {value} is not a session of the snapshot's calendar")

    known = set(cast("list[str]", snapshot.instruments.column("instrument").to_pylist()))
    missing = [i for i in config.instruments if i not in known]
    if missing:
        raise RunError(f"instruments not in the snapshot: {', '.join(missing)}")

    outside = sorted(strategy.required_instruments - set(config.instruments))
    if outside:
        raise RunError(
            f"the strategy requires instruments not in the universe: {', '.join(outside)}"
        )

    if str(strategy.price_basis) != snapshot.manifest.price_basis:
        raise RunError(
            f"the snapshot's price basis is {snapshot.manifest.price_basis!r}, the strategy "
            f"requires {str(strategy.price_basis)!r}"
        )

    # Calendar sessions, not bars: a gap in an instrument's bars is the strategy's to handle
    # (ADR 0005, Minimum history; D9 on #54).
    # Both ends included: the data view at the first decision holds the period start.
    history = sum(1 for s in sessions if config.history_start <= s <= config.period_start)
    if history < strategy.min_history:
        raise RunError(
            f"[history_start, period_start] = [{config.history_start}, {config.period_start}] "
            f"holds {history} sessions, the strategy needs min_history {strategy.min_history}"
        )
