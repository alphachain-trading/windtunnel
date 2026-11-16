"""The run config model and its canonical form (ADR 0004, Run config; ADR 0008, kernel row).

Stage 1 subset (#53): no `commission`, `borrow` or `slippage` (#57); `refit_schedule`
accepts only `never` (#56); one strategy; `backend = "native"`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from windtunnel.kernel.fill_convention import FillConvention
from windtunnel.kernel.instrument import Instrument
from windtunnel.kernel.session import Session

# A component parameter value as TOML can write it (ADR 0004, File format). Each
# component validates and normalizes its own parameters, with no defaults.
type ParamValue = (
    bool | int | float | str | date | tuple[ParamValue, ...] | Mapping[str, ParamValue]
)


class RefitSchedule(StrEnum):
    """The refit rules of ADR 0004; Run fails on every rule but `never` until #56."""

    EVERY_SESSION = "every_session"
    LAST_SESSION_OF_ISO_WEEK = "last_session_of_iso_week"
    LAST_SESSION_OF_MONTH = "last_session_of_month"
    NEVER = "never"


@dataclass(frozen=True, slots=True)
class ComponentConfig:
    """A component named by its import path (`module:Class`) plus its parameters."""

    component: str
    params: Mapping[str, ParamValue]


@dataclass(frozen=True, slots=True)
class StrategyEntry:
    """One entry of the run config's `strategies` (ADR 0004); `id` is the strategy ID."""

    id: str
    component: str
    refit_schedule: RefitSchedule
    params: Mapping[str, ParamValue]


@dataclass(frozen=True, slots=True)
class InitialCapital:
    """The initial capital: an amount and a currency; Stage 1 accepts only `USD`."""

    amount: Decimal
    currency: str


@dataclass(frozen=True, slots=True)
class RunConfig:
    """The immutable specification of exactly one run (glossary: Run config).

    Every field is required. `instruments` is stored sorted.
    """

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
    portfolio_construction: ComponentConfig
    risk_manager: ComponentConfig


def canonical_run_config(config: RunConfig) -> bytes:
    """The canonical form of a run config (ADR 0004, Canonical form), as UTF-8 JSON bytes.

    One of the two kernel functions ADR 0008 allows. The run config ID is its SHA-256;
    `run_config.json` holds exactly these bytes.
    """
    raise NotImplementedError("#53: implemented in the kernel commit")
