"""The run config model and its canonical form (ADR 0004, Run config; ADR 0008, kernel row).

Supported subset (#53): exactly one strategy entry; `backend = "native"` (checked by
Run). The model checks structure only; Run normalizes component parameters through each
component's own `normalize_params` before it computes the canonical form (decision 1 on
#62).
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import MAX_EMAX, MIN_EMIN, Context, Decimal, Inexact, Rounded, localcontext
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from windtunnel.kernel.fill_convention import FillConvention
from windtunnel.kernel.instrument import Instrument
from windtunnel.kernel.price import CASH_QUANTUM
from windtunnel.kernel.session import Session

CONFIG_SCHEMA_VERSION: Final = 1
SUPPORTED_CURRENCY: Final = "USD"

_SNAPSHOT_ID = re.compile(r"[0-9a-f]{64}")
_IMPORT_PATH = re.compile(r"[A-Za-z_][\w.]*:[A-Za-z_]\w*")
_STRATEGY_ID = re.compile(r"[a-z][a-z0-9_]*")

# A component parameter value: as TOML can write it (ADR 0004, File format), plus
# `Decimal`, which a component's normalization yields for a Decimal parameter. Each
# component validates and normalizes its own parameters, with no defaults.
type ParamValue = (
    bool | int | float | Decimal | str | date | tuple[ParamValue, ...] | Mapping[str, ParamValue]
)

# A JSON value as the canonical form writes it.
type JsonValue = bool | int | float | str | list[JsonValue] | dict[str, JsonValue] | None


class RunConfigError(ValueError):
    """A run config is invalid."""


class RefitSchedule(StrEnum):
    """The refit rules of ADR 0004 (Refit schedule); the Engine evaluates them."""

    EVERY_SESSION = "every_session"
    LAST_SESSION_OF_ISO_WEEK = "last_session_of_iso_week"
    LAST_SESSION_OF_MONTH = "last_session_of_month"
    NEVER = "never"


def _check_import_path(value: object, name: str) -> None:
    if not isinstance(value, str) or not _IMPORT_PATH.fullmatch(value):
        raise RunConfigError(f"{name} must be an import path 'module:Class', got {value!r}")


def _check_session(value: object, name: str) -> None:
    # datetime is a subclass of date; a session is a calendar label, never an instant.
    if not isinstance(value, date) or isinstance(value, datetime):
        raise RunConfigError(f"{name} must be a datetime.date, got {value!r}")


def _freeze_param(value: object, path: str) -> ParamValue:
    if isinstance(value, bool | int | str):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise RunConfigError(f"parameter {path} must be finite, got {value!r}")
        return value
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise RunConfigError(f"parameter {path} must be finite, got {value!r}")
        return value
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, list | tuple):
        return tuple(_freeze_param(v, f"{path}[{i}]") for i, v in enumerate(value))
    if isinstance(value, Mapping):
        return _freeze_params(value, path)
    raise RunConfigError(f"parameter {path} has an unsupported type: {value!r}")


def _freeze_params(params: object, path: str) -> Mapping[str, ParamValue]:
    if not isinstance(params, Mapping):
        raise RunConfigError(f"{path} must be a mapping, got {params!r}")
    frozen: dict[str, ParamValue] = {}
    for key, value in params.items():
        if not isinstance(key, str) or not key:
            raise RunConfigError(f"parameter names in {path} must be non-empty str, got {key!r}")
        frozen[key] = _freeze_param(value, f"{path}.{key}")
    return MappingProxyType(frozen)


@dataclass(frozen=True, slots=True)
class ComponentConfig:
    """A component named by its import path (`module:Class`) plus its parameters."""

    component: str
    params: Mapping[str, ParamValue]

    def __post_init__(self) -> None:
        _check_import_path(self.component, "component")
        object.__setattr__(self, "params", _freeze_params(self.params, "params"))


@dataclass(frozen=True, slots=True)
class StrategyEntry:
    """One entry of the run config's `strategies` (ADR 0004); `id` is the strategy ID."""

    id: str
    component: str
    refit_schedule: RefitSchedule
    params: Mapping[str, ParamValue]

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not _STRATEGY_ID.fullmatch(self.id):
            raise RunConfigError(f"strategy id must match [a-z][a-z0-9_]*, got {self.id!r}")
        _check_import_path(self.component, f"component of strategy {self.id!r}")
        try:
            schedule = RefitSchedule(self.refit_schedule)
        except ValueError:
            raise RunConfigError(f"unknown refit_schedule {self.refit_schedule!r}") from None
        object.__setattr__(self, "refit_schedule", schedule)
        object.__setattr__(self, "params", _freeze_params(self.params, f"params of {self.id!r}"))


@dataclass(frozen=True, slots=True)
class InitialCapital:
    """The initial capital: an amount and a currency; only `USD` is supported.

    The amount must be exactly representable at the cash scale (2); it is never rounded.
    """

    amount: Decimal
    currency: str

    def __post_init__(self) -> None:
        if not isinstance(self.amount, Decimal) or not self.amount.is_finite():
            raise RunConfigError(f"initial capital must be a finite Decimal, got {self.amount!r}")
        # Exact: `quantize` in the default context fails beyond 28 digits.
        if _exponent(_strip_zeros(self.amount)) < _exponent(CASH_QUANTUM):
            raise RunConfigError(f"initial capital {self.amount} has more than 2 decimal places")
        if self.currency != SUPPORTED_CURRENCY:
            raise RunConfigError(f"currency must be {SUPPORTED_CURRENCY!r}, got {self.currency!r}")


@dataclass(frozen=True, slots=True)
class RunConfig:
    """The immutable specification of exactly one run (glossary: Run config).

    Every field is required. `instruments` is stored sorted. Checks that need the
    snapshot (sessions of its calendar, instruments in it) belong to Run
    (`windtunnel.run.preconditions`).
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
    commission: ComponentConfig
    borrow: ComponentConfig
    slippage: ComponentConfig

    def __post_init__(self) -> None:
        if self.config_schema_version != CONFIG_SCHEMA_VERSION or isinstance(
            self.config_schema_version, bool
        ):
            raise RunConfigError(
                f"unknown config_schema_version {self.config_schema_version!r}; "
                f"supported: {CONFIG_SCHEMA_VERSION}"
            )
        if not isinstance(self.snapshot_id, str) or not _SNAPSHOT_ID.fullmatch(self.snapshot_id):
            raise RunConfigError(
                f"snapshot_id must be 64 lowercase hex characters, got {self.snapshot_id!r}"
            )
        self._check_instruments()
        for name in ("history_start", "period_start", "period_end"):
            _check_session(getattr(self, name), name)
        if not self.history_start <= self.period_start <= self.period_end:
            raise RunConfigError("history_start <= period_start <= period_end is required")
        for name, kind in (
            ("fill_convention", FillConvention),
            ("initial_capital", InitialCapital),
            ("portfolio_construction", ComponentConfig),
            ("risk_manager", ComponentConfig),
            ("commission", ComponentConfig),
            ("borrow", ComponentConfig),
            ("slippage", ComponentConfig),
        ):
            if not isinstance(getattr(self, name), kind):
                raise RunConfigError(f"{name} must be a {kind.__name__}")
        if not isinstance(self.backend, str) or not self.backend:
            raise RunConfigError(f"backend must be a non-empty str, got {self.backend!r}")
        strategies = tuple(self.strategies)
        if len(strategies) != 1 or not isinstance(strategies[0], StrategyEntry):
            raise RunConfigError("exactly one strategy entry is supported")
        object.__setattr__(self, "strategies", strategies)

    def _check_instruments(self) -> None:
        instruments = tuple(self.instruments)
        if not instruments:
            raise RunConfigError("instruments must not be empty")
        for instrument in instruments:
            if not isinstance(instrument, str) or not instrument:
                raise RunConfigError(f"an instrument must be a non-empty str, got {instrument!r}")
        duplicates = sorted({i for i in instruments if instruments.count(i) > 1})
        if duplicates:
            raise RunConfigError(f"duplicate instruments: {duplicates}")
        object.__setattr__(self, "instruments", tuple(sorted(instruments)))


def _exponent(value: Decimal) -> int:
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int):
        raise RunConfigError(f"{value!r} is not finite")
    return exponent


def _strip_zeros(value: Decimal) -> Decimal:
    """`value` without trailing zeros, exactly: never rounded, whatever its digits."""
    digits = len(value.as_tuple().digits)
    context = Context(prec=max(digits, 1), Emax=MAX_EMAX, Emin=MIN_EMIN, capitals=1)
    context.traps[Inexact] = True
    context.traps[Rounded] = True
    with localcontext(context):
        return value.normalize()


def _canonical_decimal(value: Decimal) -> str:
    """The canonical string of a finite `Decimal`: trailing zeros stripped exactly, -0 as 0.

    `"1E+6"` and `"1000000"` give the same string; nothing is ever rounded (decision 3
    on #62).
    """
    if value.is_zero():
        return "0"
    stripped = _strip_zeros(value)
    with localcontext(Context(capitals=1)):
        return str(stripped)


def _param_json(value: ParamValue) -> JsonValue:
    if isinstance(value, Decimal):
        return _canonical_decimal(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, tuple):
        return [_param_json(v) for v in value]
    if isinstance(value, Mapping):
        return {k: _param_json(v) for k, v in value.items()}
    return value


# The canonical form is compositional (ADR 0004, Canonical form): each component config
# and each strategy's configuration is one JSON object of its own, nested unchanged in the
# run config's; with sorted keys and no whitespace its bytes appear verbatim in the whole.


def _component_json(config: ComponentConfig) -> JsonValue:
    return {"component": config.component, "params": _param_json(config.params)}


def _strategy_entry_json(entry: StrategyEntry) -> JsonValue:
    return {
        "id": entry.id,
        "strategy": {
            "component": entry.component,
            "params": _param_json(entry.params),
            "refit_schedule": str(entry.refit_schedule),
        },
    }


def _run_config_json(config: RunConfig) -> JsonValue:
    return {
        "config_schema_version": config.config_schema_version,
        "snapshot_id": config.snapshot_id,
        "instruments": list(config.instruments),
        "history_start": config.history_start.isoformat(),
        "period_start": config.period_start.isoformat(),
        "period_end": config.period_end.isoformat(),
        "fill_convention": {
            "bar_offset": config.fill_convention.bar_offset,
            "price_field": str(config.fill_convention.price_field),
        },
        "backend": config.backend,
        "initial_capital": {
            "amount": _canonical_decimal(config.initial_capital.amount),
            "currency": config.initial_capital.currency,
        },
        "strategies": [_strategy_entry_json(entry) for entry in config.strategies],
        "portfolio_construction": _component_json(config.portfolio_construction),
        "risk_manager": _component_json(config.risk_manager),
        "commission": _component_json(config.commission),
        "borrow": _component_json(config.borrow),
        "slippage": _component_json(config.slippage),
    }


def canonical_run_config(config: RunConfig) -> bytes:
    """The canonical form of a run config (ADR 0004, Canonical form), as UTF-8 JSON bytes.

    A pure kernel function under ADR 0008's criterion (canonical form of the run config):
    sorted keys, no whitespace, UTF-8; `Decimal` as its exact canonical string (trailing
    zeros stripped without rounding, -0 as 0); dates in ISO format; floats in their
    shortest round-trip form; instruments sorted; each component config and each
    strategy's configuration nested as a unit.
    Expects component parameters already normalized by Run. The run config ID is its
    SHA-256; `run_config.json` holds exactly these bytes.
    """
    return json.dumps(
        _run_config_json(config),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
