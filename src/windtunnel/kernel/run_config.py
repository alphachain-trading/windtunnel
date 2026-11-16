"""The run config model and its canonical form (ADR 0004, Run config)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from windtunnel.kernel.market import FillConvention, Instrument, Session

type ParamValue = (
    str | int | float | bool | Decimal | date | tuple[ParamValue, ...] | Mapping[str, ParamValue]
)
type Params = Mapping[str, ParamValue]
"""A component's parameters; every component takes them as its only constructor
argument and validates them, with no defaults (ADR 0004)."""

type RefitSchedule = Literal[
    "every_session", "last_session_of_iso_week", "last_session_of_month", "never"
]

CONFIG_SCHEMA_VERSION = 1


@dataclass(frozen=True, slots=True)
class Component:
    """A component by import path (`module:Class`) plus its parameters."""

    component: str
    params: Params


@dataclass(frozen=True, slots=True)
class StrategyEntry:
    """One strategy of a run: its strategy ID, component and refit schedule."""

    id: str
    component: Component
    refit_schedule: RefitSchedule


@dataclass(frozen=True, slots=True)
class InitialCapital:
    amount: Decimal
    currency: Literal["USD"]


@dataclass(frozen=True, slots=True)
class RunConfig:
    """Everything that determines a run's result. Stage 1 cost fields arrive with #57."""

    config_schema_version: int
    snapshot_id: str
    instruments: tuple[Instrument, ...]
    history_start: Session
    period_start: Session
    period_end: Session
    fill_convention: FillConvention
    backend: str
    initial_capital: InitialCapital
    strategies: tuple[StrategyEntry, ...]
    portfolio_construction: Component
    risk_manager: Component


def canonical_run_config(config: RunConfig) -> bytes:
    """The canonical JSON of a run config (ADR 0004, Canonical form)."""
    raise NotImplementedError
