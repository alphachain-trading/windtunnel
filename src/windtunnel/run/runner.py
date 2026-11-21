"""The Run layer's entry point (ADR 0008, Wiring).

Provenance and the run ID follow the decision on #63: the run ID is the SHA-256 of the
canonical (run config ID, code identity, environment); git is retrieval metadata only
(`windtunnel.run.provenance`). Run's preconditions on the snapshot are #54.

An invalid run config yields no run: it fails before the run ID, with no run log and no
run result. Failures during a run go to the run log (decision 1 on the implementation
plan of #62, replacing the rationale of decision 2 on #57).
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import platform
import socket
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from windtunnel.analysis import PerformanceMetrics, performance_metrics
from windtunnel.cost_model import Borrow, Commission, Slippage
from windtunnel.decision_pipeline import DecisionPipeline, PortfolioConstruction, RiskManager
from windtunnel.kernel import (
    ComponentConfig,
    Provenance,
    ResultTables,
    RunConfig,
    RunMetadata,
    RunResult,
    StrategyEntry,
    canonical_run_config,
)
from windtunnel.order_management import InMemoryOrderManagement
from windtunnel.persistence import write_run_result
from windtunnel.portfolio_accounting import InMemoryPortfolioAccounting
from windtunnel.run.backend_registry import BACKENDS, BackendClass
from windtunnel.run.data_root import ResolvedDataRoot, resolve_data_root
from windtunnel.run.errors import RunError
from windtunnel.run.logs import run_logging
from windtunnel.run.normalization import normalize_run_config, resolve_component
from windtunnel.run.provenance import local_modules_loaded_since, record_provenance
from windtunnel.snapshot import read_snapshot
from windtunnel.strategy_interface import Strategy

_logger = logging.getLogger(__name__)

# One started-at form for the run log, the mismatch directory and `run_metadata.json`
# (ADR 0006, Started at).
STARTED_AT_FORMAT = "%Y%m%dT%H%M%S.%fZ"


@dataclass(frozen=True, slots=True)
class _Clock:
    """Started at, and the monotonic time it was taken, for the run's duration."""

    started_at: str
    monotonic_start: float

    def run_metadata(self) -> RunMetadata:
        return RunMetadata(
            started_at=self.started_at,
            duration_seconds=round(time.monotonic() - self.monotonic_start, 6),
            hostname=socket.gethostname(),
            os_kernel_release=platform.release(),
        )


@dataclass(frozen=True, slots=True)
class CompletedRun:
    """What Run returns: where the run result is stored and its performance metrics."""

    run_id: str
    run_dir: Path
    performance_metrics: PerformanceMetrics


def _sha256_json(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _run_id(run_config_id: str, provenance: Provenance) -> str:
    """SHA-256 of the canonical (run config ID, code identity, environment) (ADR 0004).

    The environment is encoded as in `provenance.json`, so the run ID can be recomputed
    from a stored run result; retrieval metadata is not part of it.
    """
    return _sha256_json(
        {
            "run_config_id": run_config_id,
            "code_identity": provenance.code_identity,
            "environment": dataclasses.asdict(provenance.environment),
        }
    )


def _component_modules(config: RunConfig) -> list[str]:
    components: list[ComponentConfig | StrategyEntry] = [
        *config.strategies,
        config.portfolio_construction,
        config.risk_manager,
        config.commission,
        config.borrow,
        config.slippage,
    ]
    return [c.component.partition(":")[0] for c in components]


def _construct(config: ComponentConfig | StrategyEntry) -> object:
    # The run config is normalized and its classes checked, so only construction is left.
    component_class = resolve_component(config.component, ())
    try:
        return component_class(config.params)
    except ValueError as error:
        raise RunError(f"cannot construct {config.component!r}: {error}") from error


def run(config: RunConfig, *, data_root: Path | None = None, log_file: bool = True) -> CompletedRun:
    """Execute one run config and store its run result under `<data root>/runs/`.

    The data root comes from `resolve_data_root(data_root)`: the argument, then
    `WINDTUNNEL_DATA`, then the platform default (ADR 0002, Data root); Run logs it and
    its source at the start. Run normalizes the run config first (`normalize_run_config`):
    the backend is checked on its class (known, and supporting the fill convention),
    components are loaded by import path, their interface members checked on the class
    and their parameters normalized; the run config ID is computed from the normalized
    form, which the run result stores. Components are constructed as
    `Class(normalized params)`. A run that fails leaves no run result.

    `log_file` (a run option, ADR 0004) writes the run log to
    `<data root>/logs/<run ID>-<started at>.log` from the moment the run ID is known; it
    is kept when the run fails. An invalid run config (an unknown backend, a fill
    convention the backend does not support, a component that cannot be loaded or lacks
    an interface member, or invalid parameters, all raised as `RunConfigError`) and
    failures of the data root or provenance happen before the run ID and produce no run
    log. Failures during the run are written to it (ADR 0004, Checks before and after
    the run ID), including local modules loaded during the run, which fail it before
    the run result is written. Logging never affects the run result.
    """
    resolved = resolve_data_root(data_root)
    config = normalize_run_config(config)
    # normalize_run_config checked the backend, so the lookup cannot fail.
    backend = BACKENDS[config.backend]
    run_config_id = hashlib.sha256(canonical_run_config(config)).hexdigest()
    provenance, loaded_at_start = record_provenance(_component_modules(config))
    run_id = _run_id(run_config_id, provenance)
    started_at = datetime.now(UTC).strftime(STARTED_AT_FORMAT)
    started = time.monotonic()
    log_path = resolved.logs_dir / f"{run_id}-{started_at}.log" if log_file else None
    with run_logging(run_id, log_path):
        _logger.info(
            "run started: run ID %s, run config ID %s, snapshot ID %s",
            run_id,
            run_config_id,
            config.snapshot_id,
        )
        _logger.info("data root %s", resolved)
        _logger.info(
            "code identity %s, reproducible %s", provenance.code_identity, provenance.reproducible
        )
        for reason in provenance.not_reproducible:
            _logger.info("not reproducible: %s %s %s", reason.kind, reason.subject, reason.detail)
        try:
            completed = _execute(
                config,
                resolved,
                backend,
                run_config_id,
                run_id,
                provenance,
                loaded_at_start,
                _Clock(started_at, started),
            )
        except BaseException as error:
            _logger.error("run failed: %s", error, exc_info=True)
            raise
        _logger.info("run finished: %s", completed.run_dir)
        return completed


def _execute(
    config: RunConfig,
    root: ResolvedDataRoot,
    backend_class: BackendClass,
    run_config_id: str,
    run_id: str,
    provenance: Provenance,
    loaded_at_start: frozenset[str],
    clock: _Clock,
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
    backend = backend_class(cast(Slippage, slippage))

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
    # The code identity covers only what was loaded at run start (decision 4 on #63).
    loaded_during_run = local_modules_loaded_since(loaded_at_start)
    if loaded_during_run:
        raise RunError(
            f"local modules were loaded during the run, after the code identity was "
            f"recorded: {loaded_during_run}; import them before the run starts"
        )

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
        run_metadata=clock.run_metadata(),
    )
    run_dir = write_run_result(base, result).run_dir
    # Analysis reads the stored run result, so fresh and stored runs take one path.
    return CompletedRun(
        run_id=run_id, run_dir=run_dir, performance_metrics=performance_metrics(run_dir)
    )
