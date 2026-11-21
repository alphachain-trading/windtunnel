"""The Run layer's entry point (ADR 0008, Wiring).

Stage 1 subset (#53): partial provenance (git commit SHA and dirty flag, #63); no
strict mode (#63); Run's preconditions on the snapshot are #54.

An invalid run config yields no run: it fails before the run ID, with no run log and no
run result. Failures during a run go to the run log (decision 1 on the implementation
plan of #62, replacing the rationale of decision 2 on #57).
"""

from __future__ import annotations

import hashlib
import json
import logging
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import windtunnel
from windtunnel.analysis import PerformanceMetrics, performance_metrics
from windtunnel.backends.native import NAME as NATIVE
from windtunnel.backends.native import NativeBackend
from windtunnel.cost_model import Borrow, Commission, Slippage
from windtunnel.decision_pipeline import DecisionPipeline, PortfolioConstruction, RiskManager
from windtunnel.engine import Engine
from windtunnel.kernel import (
    ComponentConfig,
    Provenance,
    ResultTables,
    RunConfig,
    RunResult,
    StrategyEntry,
    canonical_run_config,
)
from windtunnel.order_management import InMemoryOrderManagement
from windtunnel.persistence import write_run_result
from windtunnel.portfolio_accounting import InMemoryPortfolioAccounting
from windtunnel.run.data_root import ResolvedDataRoot, resolve_data_root
from windtunnel.run.errors import RunError
from windtunnel.run.logs import run_logging
from windtunnel.run.normalization import normalize_run_config, resolve_component
from windtunnel.snapshot import read_snapshot
from windtunnel.strategy_interface import Strategy

_logger = logging.getLogger(__name__)

# The repo root, resolved from the package location (src/windtunnel/__init__.py).
_REPO_ROOT: Final = Path(windtunnel.__file__).resolve().parents[2]

# Each backend is constructed with the run's slippage component (ADR 0008).
_BACKENDS: Final[Mapping[str, Callable[[Slippage], Engine]]] = {NATIVE: NativeBackend}


@dataclass(frozen=True, slots=True)
class CompletedRun:
    """What Run returns: where the run result is stored and its performance metrics."""

    run_id: str
    run_dir: Path
    performance_metrics: PerformanceMetrics


def _git(*args: str) -> str:
    try:
        completed = subprocess.run(
            ["git", *args], cwd=_REPO_ROOT, capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError) as error:
        raise RunError(f"cannot record provenance: git {' '.join(args)} failed: {error}") from error
    return completed.stdout


def _provenance() -> Provenance:
    # Untracked files count as dirty: an untracked module can be imported (ADR 0004).
    return Provenance(
        git_commit=_git("rev-parse", "HEAD").strip(),
        dirty=_git("status", "--porcelain").strip() != "",
    )


def _sha256_json(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _construct(config: ComponentConfig | StrategyEntry) -> object:
    # The run config is normalized and its classes checked, so only construction is left.
    component_class = resolve_component(config.component, ())
    try:
        return component_class(config.params)
    except ValueError as error:
        raise RunError(f"cannot construct {config.component!r}: {error}") from error


def _check_stage_1(config: RunConfig, backend: Engine) -> None:
    if config.fill_convention not in backend.fill_conventions:
        raise RunError(
            f"backend {config.backend!r} does not support fill convention "
            f"({config.fill_convention.bar_offset}, {config.fill_convention.price_field})"
        )


def run(config: RunConfig, *, data_root: Path | None = None, log_file: bool = True) -> CompletedRun:
    """Execute one run config and store its run result under `<data root>/runs/`.

    The data root comes from `resolve_data_root(data_root)`: the argument, then
    `WINDTUNNEL_DATA`, then the platform default (ADR 0002, Data root); Run logs it and
    its source at the start. Run normalizes the run config first (`normalize_run_config`):
    components are loaded by import path, their interface members checked on the class
    and their parameters normalized; the run config ID is computed from the normalized
    form, which the run result stores. Components are constructed as
    `Class(normalized params)`. A run that fails leaves no run result.

    `log_file` (a run option, ADR 0004) writes the run log to
    `<data root>/logs/<run ID>-<started at>.log` from the moment the run ID is known; it
    is kept when the run fails. An invalid run config (an unknown backend, raised as
    `RunError`; a component that cannot be loaded or lacks an interface member, or
    invalid parameters, raised as `RunConfigError`) and failures of the data root or
    provenance happen before the run ID and produce no run log. Failures during the run
    are written to it, including an unsupported fill convention, which needs the
    constructed backend. Logging never affects the run result.
    """
    resolved = resolve_data_root(data_root)
    backend_factory = _BACKENDS.get(config.backend)
    if backend_factory is None:
        raise RunError(f"unknown backend {config.backend!r}; Stage 1 has {sorted(_BACKENDS)}")

    config = normalize_run_config(config)
    run_config_id = hashlib.sha256(canonical_run_config(config)).hexdigest()
    provenance = _provenance()
    run_id = _sha256_json(
        {
            "run_config_id": run_config_id,
            "provenance": {"git_commit": provenance.git_commit, "dirty": provenance.dirty},
        }
    )
    started_at = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    log_path = resolved.logs_dir / f"{run_id}-{started_at}.log" if log_file else None
    with run_logging(run_id, log_path):
        _logger.info(
            "run started: run ID %s, run config ID %s, snapshot ID %s",
            run_id,
            run_config_id,
            config.snapshot_id,
        )
        _logger.info("data root %s", resolved)
        try:
            completed = _execute(
                config, resolved, backend_factory, run_config_id, run_id, provenance
            )
        except BaseException as error:
            _logger.error("run failed: %s", error, exc_info=True)
            raise
        _logger.info("run finished: %s", completed.run_dir)
        return completed


def _execute(
    config: RunConfig,
    root: ResolvedDataRoot,
    backend_factory: Callable[[Slippage], Engine],
    run_config_id: str,
    run_id: str,
    provenance: Provenance,
) -> CompletedRun:
    base = root.runs_dir
    if (base / run_id).exists():
        raise RunError(f"run result {base / run_id} already exists; repeat runs are #64")

    snapshot = read_snapshot(root.snapshot_store, config.snapshot_id)
    entry = config.strategies[0]
    strategy = _construct(entry)
    portfolio_construction = _construct(config.portfolio_construction)
    risk_manager = _construct(config.risk_manager)
    slippage = _construct(config.slippage)
    backend = backend_factory(cast(Slippage, slippage))
    _check_stage_1(config, backend)

    order_management = InMemoryOrderManagement()
    commission = _construct(config.commission)
    borrow = _construct(config.borrow)
    accounting = InMemoryPortfolioAccounting(
        config.initial_capital.amount, cast(Commission, commission), cast(Borrow, borrow)
    )
    pipeline = DecisionPipeline(
        strategy_id=entry.id,
        strategy=cast(Strategy, strategy),
        universe=config.instruments,
        portfolio_construction=cast(PortfolioConstruction, portfolio_construction),
        risk_manager=cast(RiskManager, risk_manager),
        order_management=order_management,
    )
    backend.run(config, snapshot, pipeline, accounting, order_management)

    result = RunResult(
        run_config=config,
        run_config_id=run_config_id,
        run_id=run_id,
        provenance=provenance,
        tables=ResultTables(
            ledger_cash=accounting.ledger_cash_table(),
            ledger_positions=accounting.ledger_positions_table(),
            cost_lines=accounting.cost_lines_table(),
            orders=order_management.orders_table(),
            fills=order_management.fills_table(),
        ),
    )
    run_dir = write_run_result(base, result)
    # Analysis reads the stored run result, so fresh and stored runs take one path.
    return CompletedRun(
        run_id=run_id, run_dir=run_dir, performance_metrics=performance_metrics(run_dir)
    )
