"""Run's normalization of a run config and the run config ID (ADR 0004, Canonical form).

Run is the single place where the run config is checked and component parameters are
normalized (decision 1 on #62, decision on #100): it first checks that the backend is
known and supports the fill convention, on the backend class; then it resolves each
component by import path, checks its interface members on the class and replaces its
parameters by `Class.normalize_params(params)`; only then is the canonical form
computed. A run config read from TOML and one built in Python thus give
the same run config ID, and the ID is computable without executing a run.

Every failure here means an invalid run config: it raises `RunConfigError` before the
run ID is known, so it leaves no run log and no run result (ADR 0004, Checks before and
after the run ID).
"""

from __future__ import annotations

import dataclasses
import hashlib
import importlib
from collections.abc import Mapping
from typing import Final, get_protocol_members

from windtunnel.cost_model import Borrow, Commission, Slippage
from windtunnel.decision_pipeline import PortfolioConstruction, RiskManager
from windtunnel.kernel import (
    ComponentConfig,
    ParamValue,
    RunConfig,
    RunConfigError,
    StrategyEntry,
    canonical_run_config,
)
from windtunnel.run.backend_registry import backend_class
from windtunnel.strategy_interface import Strategy

NORMALIZE: Final = "normalize_params"
PUBLIC_PREFIX: Final = "windtunnel.components."


def _members(interface: type) -> tuple[str, ...]:
    # Derived from the interface's Protocol, so the check cannot drift from it (#104);
    # sorted, so the missing members of a component are reported in a stable order.
    return tuple(sorted(get_protocol_members(interface)))


# The members each component kind's interface requires, checked on the class.
STRATEGY_MEMBERS: Final = _members(Strategy)
PORTFOLIO_CONSTRUCTION_MEMBERS: Final = _members(PortfolioConstruction)
RISK_MANAGER_MEMBERS: Final = _members(RiskManager)
COMMISSION_MEMBERS: Final = _members(Commission)
BORROW_MEMBERS: Final = _members(Borrow)
SLIPPAGE_MEMBERS: Final = _members(Slippage)


def resolve_component(import_path: str, members: tuple[str, ...]) -> type:
    """The class named by `import_path` (`module:Class`), with every one of `members`."""
    module_name, _, class_name = import_path.partition(":")
    try:
        component_class = getattr(importlib.import_module(module_name), class_name)
    except (ImportError, AttributeError) as error:
        raise RunConfigError(f"cannot load component {import_path!r}: {error}") from error
    if not isinstance(component_class, type):
        raise RunConfigError(f"component {import_path!r} is not a class")
    missing = [m for m in members if not hasattr(component_class, m)]
    if missing:
        raise RunConfigError(f"component {import_path!r} lacks {missing}")
    return component_class


def _check_public_path(import_path: str) -> None:
    """Reject a built-in component named by an internal module (ADR 0004, component naming).

    A built-in is named `windtunnel.components.<kind>:<Class>`, so that moving an internal
    module does not change the run config ID. Components outside `windtunnel.components`
    are not checked.
    """
    module_name, _, class_name = import_path.partition(":")
    if not module_name.startswith(PUBLIC_PREFIX):
        return
    kind, _, internal = module_name.removeprefix(PUBLIC_PREFIX).partition(".")
    if internal:
        raise RunConfigError(
            f"component {import_path!r} is an internal path; "
            f"use the public path '{PUBLIC_PREFIX}{kind}:{class_name}'"
        )


def _normalized_params(
    import_path: str, params: Mapping[str, ParamValue], members: tuple[str, ...]
) -> Mapping[str, ParamValue]:
    _check_public_path(import_path)
    component_class = resolve_component(import_path, members)
    try:
        normalized = getattr(component_class, NORMALIZE)(params)
    except ValueError as error:
        raise RunConfigError(f"invalid parameters for {import_path!r}: {error}") from error
    if not isinstance(normalized, Mapping):
        raise RunConfigError(f"{import_path!r}.{NORMALIZE} returned {normalized!r}, not a mapping")
    return normalized


def _normalized_component(config: ComponentConfig, members: tuple[str, ...]) -> ComponentConfig:
    params = _normalized_params(config.component, config.params, members)
    return ComponentConfig(config.component, params)


def _normalized_entry(entry: StrategyEntry) -> StrategyEntry:
    params = _normalized_params(entry.component, entry.params, STRATEGY_MEMBERS)
    return dataclasses.replace(entry, params=params)


def normalize_run_config(config: RunConfig) -> RunConfig:
    """`config` with every component's parameters normalized by the component itself.

    Idempotent. Raises `RunConfigError` if the backend is unknown or does not support the
    fill convention, or if a component cannot be loaded, lacks a member of its interface
    or rejects its parameters.
    """
    backend_class(config)
    return dataclasses.replace(
        config,
        strategies=tuple(_normalized_entry(entry) for entry in config.strategies),
        portfolio_construction=_normalized_component(
            config.portfolio_construction, PORTFOLIO_CONSTRUCTION_MEMBERS
        ),
        risk_manager=_normalized_component(config.risk_manager, RISK_MANAGER_MEMBERS),
        commission=_normalized_component(config.commission, COMMISSION_MEMBERS),
        borrow=_normalized_component(config.borrow, BORROW_MEMBERS),
        slippage=_normalized_component(config.slippage, SLIPPAGE_MEMBERS),
    )


def run_config_id(config: RunConfig) -> str:
    """The run config ID: SHA-256 of the canonical form of the normalized `config`.

    Computable without executing a run (decision 1 on #62); `run` stores the same ID.
    """
    return hashlib.sha256(canonical_run_config(normalize_run_config(config))).hexdigest()
