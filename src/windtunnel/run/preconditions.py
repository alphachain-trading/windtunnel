"""Run's preconditions on the snapshot (ADR 0002, Validation before the first step).

They run after the components are built, because `min_history`, `required_instruments`
and `trace_kinds` belong to the strategy instance, and before the backend starts, so they
hold for every backend. The trace selection is checked against the declared trace kinds
here (ADR 0004, Checks before and after the run ID). A failed precondition raises
`RunError` naming the check and the values. Snapshot integrity and the snapshot schema
version are verified by the reader (ADR 0002, Immutability), and the ordering
`history_start <= period_start <= period_end` by `RunConfig`.

The calendar is the snapshot's sessions, so the dates being sessions of it also puts
`[history_start, period_end]` inside the snapshot (D7 on #54).

The data-quality check covers the run's instruments from `history_start` to `period_end`,
not only the period, because a refit reads data before the period starts (D14 on #18).
The stored report counts over each instrument's whole span, so the report is recomputed on
those bars (D2 on #165). A finding in a fatal category fails the run; any other finding is
logged as a warning (D1, D3 on #165).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import fields
from datetime import date
from typing import Final, cast

import pyarrow.compute as pc

from windtunnel.kernel import Instrument, RunConfig
from windtunnel.run.errors import RunError
from windtunnel.snapshot import (
    Category,
    InstrumentDataQuality,
    Snapshot,
    data_quality_report,
)
from windtunnel.strategy_interface import Strategy

_logger = logging.getLogger(__name__)

# Values no market can produce (D1 on #165), in the field order of InstrumentDataQuality.
FATAL_CATEGORIES: Final = ("non_positive_price", "negative_volume", "inconsistent_ohlc")


def check_preconditions(
    config: RunConfig, snapshot: Snapshot, strategy: Strategy, trace: frozenset[str]
) -> None:
    """Fail with `RunError` unless the run config, the snapshot, the strategy and the
    trace selection fit."""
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

    # The run's only component with trace kinds is its strategy (ADR 0005, Trace).
    undeclared = sorted(trace - set(strategy.trace_kinds))
    if undeclared:
        raise RunError(
            f"trace selects kinds no component of the run declares: {', '.join(undeclared)}; "
            f"declared: {', '.join(sorted(strategy.trace_kinds)) or 'none'}"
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

    _check_data_quality(config, snapshot)


def _check_data_quality(config: RunConfig, snapshot: Snapshot) -> None:
    window = f"[history_start, period_end] = [{config.history_start}, {config.period_end}]"
    findings = [
        (instrument, name, category)
        for instrument, quality in sorted(_report(config, snapshot).items())
        for name, category in _categories(quality)
        if category.count > 0
    ]
    fatal = [f for f in findings if f[1] in FATAL_CATEGORIES]
    if fatal:
        raise RunError(
            f"data-quality findings in {window}: " + "; ".join(_describe(*f) for f in fatal)
        )
    for finding in findings:
        _logger.warning("data-quality finding in %s, not fatal: %s", window, _describe(*finding))


def _report(config: RunConfig, snapshot: Snapshot) -> Mapping[Instrument, InstrumentDataQuality]:
    """The data-quality report on the run's instruments, both ends of the range included."""
    session = pc.field("session")
    in_range = (session >= config.history_start) & (session <= config.period_end)
    bars = snapshot.bars.filter(pc.field("instrument").isin(list(config.instruments)) & in_range)
    return data_quality_report(bars, snapshot.calendar.filter(in_range)).instruments


def _categories(quality: InstrumentDataQuality) -> list[tuple[str, Category]]:
    """Every category in field order; `nulls` per column, as `nulls.<column>`."""
    categories: list[tuple[str, Category]] = []
    for field in fields(quality):
        value = getattr(quality, field.name)
        if field.name == "nulls":
            categories += [(f"nulls.{column}", c) for column, c in value.items()]
        elif isinstance(value, Category):
            categories.append((field.name, value))
    return categories


def _describe(instrument: Instrument, name: str, category: Category) -> str:
    return f"{instrument} {name} {category.count}, first session {category.example_sessions[0]}"
