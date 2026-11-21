"""Loading a run config from its TOML file (ADR 0004, File format; decision 6 on #62).

The loader checks structure only: every key required, unknown keys rejected at every
level, the types TOML must use. Component parameters are passed on as written; Run
normalizes them through each component (decision 1 on #62). There are no defaults.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Final

from windtunnel.kernel import (
    CONFIG_SCHEMA_VERSION,
    ComponentConfig,
    FillConvention,
    InitialCapital,
    Instrument,
    RunConfig,
    RunConfigError,
    Session,
    StrategyEntry,
)

_COMPONENTS: Final = ("portfolio_construction", "risk_manager", "commission", "borrow", "slippage")
_SESSIONS: Final = ("history_start", "period_start", "period_end")
_TOP_LEVEL: Final = frozenset(
    {
        "config_schema_version",
        "snapshot_id",
        "instruments",
        *_SESSIONS,
        "fill_convention",
        "backend",
        "initial_capital",
        "strategies",
        *_COMPONENTS,
    }
)
_STRATEGY_ENTRY: Final = frozenset({"id", "component", "refit_schedule", "params"})
_COMPONENT: Final = frozenset({"component", "params"})


def load_run_config(path: Path) -> RunConfig:
    """Read and validate the run config in the TOML file at `path`.

    Raises `RunConfigError`, naming the file, on invalid TOML or an invalid run config;
    `OSError` if the file cannot be read. The parameters are not yet normalized: `run`
    and `run_config_id` do that.
    """
    try:
        with path.open("rb") as file:
            data = tomllib.load(file)
    except tomllib.TOMLDecodeError as error:
        raise RunConfigError(f"{path}: invalid TOML: {error}") from error
    try:
        return _run_config(data)
    except RunConfigError as error:
        raise RunConfigError(f"{path}: {error}") from error


def _table(value: object, where: str, keys: frozenset[str]) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise RunConfigError(f"{where} must be a table, got {value!r}")
    unknown, missing = sorted(set(value) - keys), sorted(keys - set(value))
    if unknown:
        raise RunConfigError(f"unknown keys in {where}: {unknown}")
    if missing:
        raise RunConfigError(f"missing keys in {where}: {missing}")
    return value


def _array(value: object, where: str) -> list[object]:
    if not isinstance(value, list):
        raise RunConfigError(f"{where} must be an array, got {value!r}")
    return value


def _string(value: object, where: str) -> str:
    if not isinstance(value, str):
        raise RunConfigError(f"{where} must be a string, got {value!r}")
    return value


def _session(value: object, where: str) -> Session:
    # A session only as a TOML local date: not a string, not a datetime (decision 4 on #62).
    if not isinstance(value, date) or isinstance(value, datetime):
        raise RunConfigError(f"{where} must be a TOML local date, got {value!r}")
    return Session(value)


def _params(value: object, where: str) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise RunConfigError(f"{where} must be a table, got {value!r}")
    return value


def _check_version(data: Mapping[str, object]) -> None:
    # Checked first, so a file of another schema version fails on its version alone.
    if "config_schema_version" not in data:
        raise RunConfigError("missing key config_schema_version")
    version = data["config_schema_version"]
    if isinstance(version, bool) or version != CONFIG_SCHEMA_VERSION:
        raise RunConfigError(
            f"unknown config_schema_version {version!r}; supported: {CONFIG_SCHEMA_VERSION}"
        )


def _fill_convention(value: object) -> FillConvention:
    table = _table(value, "fill_convention", frozenset({"bar_offset", "price_field"}))
    bar_offset = table["bar_offset"]
    if isinstance(bar_offset, bool) or not isinstance(bar_offset, int):
        raise RunConfigError(f"fill_convention.bar_offset must be an integer, got {bar_offset!r}")
    price_field = _string(table["price_field"], "fill_convention.price_field")
    try:
        return FillConvention(bar_offset, price_field)  # type: ignore[arg-type]  # validated by FillConvention
    except ValueError as error:
        raise RunConfigError(f"fill_convention: {error}") from error


def _initial_capital(value: object) -> InitialCapital:
    table = _table(value, "initial_capital", frozenset({"amount", "currency"}))
    # A Decimal only as a string (decision 4 on #62); Decimal(str) is exact.
    raw = _string(table["amount"], "initial_capital.amount")
    try:
        amount = Decimal(raw)
    except InvalidOperation:
        raise RunConfigError(f"initial_capital.amount is not a decimal number: {raw!r}") from None
    return InitialCapital(amount, _string(table["currency"], "initial_capital.currency"))


def _strategy_entry(value: object, where: str) -> StrategyEntry:
    table = _table(value, where, _STRATEGY_ENTRY)
    return StrategyEntry(
        id=_string(table["id"], f"{where}.id"),
        component=_string(table["component"], f"{where}.component"),
        refit_schedule=_string(table["refit_schedule"], f"{where}.refit_schedule"),  # type: ignore[arg-type]  # validated by StrategyEntry
        params=_params(table["params"], f"{where}.params"),  # type: ignore[arg-type]  # frozen and checked by StrategyEntry
    )


def _component(value: object, name: str) -> ComponentConfig:
    table = _table(value, name, _COMPONENT)
    return ComponentConfig(
        component=_string(table["component"], f"{name}.component"),
        params=_params(table["params"], f"{name}.params"),  # type: ignore[arg-type]  # frozen and checked by ComponentConfig
    )


def _run_config(data: Mapping[str, object]) -> RunConfig:
    _check_version(data)
    table = _table(data, "the run config", _TOP_LEVEL)
    instruments = tuple(
        Instrument(_string(x, f"instruments[{i}]"))
        for i, x in enumerate(_array(table["instruments"], "instruments"))
    )
    strategies = tuple(
        _strategy_entry(x, f"strategies[{i}]")
        for i, x in enumerate(_array(table["strategies"], "strategies"))
    )
    components = {name: _component(table[name], name) for name in _COMPONENTS}
    return RunConfig(
        config_schema_version=CONFIG_SCHEMA_VERSION,
        snapshot_id=_string(table["snapshot_id"], "snapshot_id"),
        instruments=instruments,
        history_start=_session(table["history_start"], "history_start"),
        period_start=_session(table["period_start"], "period_start"),
        period_end=_session(table["period_end"], "period_end"),
        fill_convention=_fill_convention(table["fill_convention"]),
        backend=_string(table["backend"], "backend"),
        initial_capital=_initial_capital(table["initial_capital"]),
        strategies=strategies,
        portfolio_construction=components["portfolio_construction"],
        risk_manager=components["risk_manager"],
        commission=components["commission"],
        borrow=components["borrow"],
        slippage=components["slippage"],
    )
