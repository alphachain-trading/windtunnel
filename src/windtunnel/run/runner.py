"""The Run layer's entry point (ADR 0008, Wiring).

Provenance and the run ID follow the decision on #63: the run ID is the SHA-256 of the
canonical (run config ID, code identity, environment); git is retrieval metadata only
(`windtunnel.run.provenance`). Run's preconditions are in `windtunnel.run.preconditions`.

An invalid run config yields no run: it fails before the run ID, with no run log and no
run result. Failures during a run go to the run log (decision 1 on the implementation
plan of #62, replacing the rationale of decision 2 on #57).
"""

from __future__ import annotations

import dataclasses
import hashlib
import logging
import platform
import socket
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import cast

from windtunnel.analysis import PerformanceMetrics, analyse_run
from windtunnel.cost_model import Borrow, Commission, RoundTripLeg, Slippage, round_trip_cost
from windtunnel.decision_pipeline import DecisionPipeline, PortfolioConstruction, RiskManager
from windtunnel.engine import data_view, ex_session_dividends, load_market_data, mark_prices
from windtunnel.kernel import (
    ComponentConfig,
    Instrument,
    JsonValue,
    LedgerCashRow,
    Provenance,
    ResultTables,
    RunConfig,
    RunMetadata,
    RunOutcome,
    RunResult,
    Session,
    StrategyEntry,
    canonical_json,
)
from windtunnel.order_management import InMemoryOrderManagement
from windtunnel.persistence import (
    FingerprintMismatchError,
    read_run_result,
    store_trace,
    stored_run_dir,
    trace_kind_dir,
    write_run_result,
)
from windtunnel.portfolio_accounting import InMemoryPortfolioAccounting
from windtunnel.run.backend_registry import BACKENDS, BackendClass
from windtunnel.run.data_root import ResolvedDataRoot, resolve_data_root
from windtunnel.run.errors import RunError
from windtunnel.run.logs import run_logging
from windtunnel.run.normalization import normalize_run_config, resolve_component, run_config_id
from windtunnel.run.preconditions import check_preconditions
from windtunnel.run.provenance import local_modules_loaded_since, record_provenance
from windtunnel.snapshot import Snapshot, read_snapshot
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


class OnExistingRun(StrEnum):
    """The run option for a repeat run (ADR 0006, Repeat runs; glossary: Repeat run).

    `fail` fails before the first step and `skip` returns the stored run result without
    running, both after an up-front check; `verify` runs in full and compares
    fingerprints, without an up-front check.
    """

    FAIL = "fail"
    SKIP = "skip"
    VERIFY = "verify"


@dataclass(frozen=True, slots=True)
class CompletedRun:
    """What Run returns: the run outcome, the run directory and its performance metrics.

    For `reproduced` and `skipped` the run directory is the existing one.
    """

    run_id: str
    run_dir: Path
    performance_metrics: PerformanceMetrics
    outcome: RunOutcome


def _run_id(run_config_id: str, provenance: Provenance) -> str:
    """SHA-256 of the canonical (run config ID, code identity, environment) (ADR 0004).

    The environment is encoded as in `provenance.json`, so the run ID can be recomputed
    from a stored run result; retrieval metadata is not part of it.
    """
    value: JsonValue = {
        "run_config_id": run_config_id,
        "code_identity": provenance.code_identity,
        "environment": dataclasses.asdict(provenance.environment),
    }
    return hashlib.sha256(canonical_json(value)).hexdigest()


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


def _check_trace_option(trace: object, on_existing_run: OnExistingRun) -> None:
    """Refuse the trace selection before the run ID (ADR 0004; D10 on #41)."""
    if not isinstance(trace, frozenset) or not all(isinstance(k, str) for k in trace):
        raise RunError(f"trace must be a frozenset of str, got {trace!r}")
    if trace and on_existing_run is OnExistingRun.SKIP:
        raise RunError(
            f"trace {sorted(trace)} with on_existing_run skip: skip does not run, so it "
            "cannot store trace records; use verify"
        )


def run(
    config: RunConfig,
    *,
    data_root: Path | None = None,
    log_file: bool = True,
    on_existing_run: OnExistingRun = OnExistingRun.VERIFY,
    trace: frozenset[str] = frozenset(),
) -> CompletedRun:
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
    the run result is written, as does a ledger without one row per period session.
    Logging never affects the run result.

    `on_existing_run` (a run option, ADR 0006, Repeat runs) decides what happens when the
    run ID already has a run result: `verify` (the default) runs in full and compares
    fingerprints, giving the outcome `reproduced` or failing with the differing tables
    and the mismatch directory; `fail` fails before the first step; `skip` returns the
    stored run result with the outcome `skipped`. The run log records the outcome, the
    fingerprint and the run directory.

    `trace` (a run option, the trace selection; ADR 0005, Trace) names the trace kinds the
    run stores, empty by default. It must be a `frozenset` of `str`, and `skip` with a
    non-empty selection is refused, both before the run ID, as `RunError`. A selected kind
    that no component declares fails the run before the first step. After Persistence
    stored the run result with the outcome `new` or `reproduced`, never after a mismatch,
    the selected kinds are stored next to it in sorted order; a kind stored already is
    reused if equal and fails the run otherwise (ADR 0006, Trace records).
    """
    _check_trace_option(trace, on_existing_run)
    resolved = resolve_data_root(data_root)
    config_id = run_config_id(config)
    config = normalize_run_config(config)
    # normalize_run_config checked the backend, so the lookup cannot fail.
    backend = BACKENDS[config.backend]
    provenance, loaded_at_start = record_provenance(_component_modules(config))
    run_id = _run_id(config_id, provenance)
    started_at = datetime.now(UTC).strftime(STARTED_AT_FORMAT)
    started = time.monotonic()
    log_path = resolved.logs_dir / f"{run_id}-{started_at}.log" if log_file else None
    with run_logging(run_id, log_path):
        _logger.info(
            "run started: run ID %s, run config ID %s, snapshot ID %s",
            run_id,
            config_id,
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
                config_id,
                run_id,
                provenance,
                loaded_at_start,
                _Clock(started_at, started),
                on_existing_run,
                log_path,
                trace,
            )
        except BaseException as error:
            _logger.error("run failed: %s", error, exc_info=True)
            raise
        _logger.info("run finished: %s", completed.run_dir)
        return completed


def _check_ledger_cash(
    config: RunConfig, snapshot: Snapshot, ledger_cash: tuple[LedgerCashRow, ...]
) -> None:
    """Fail with `RunError` unless `ledger_cash` has one row per session of the snapshot's
    calendar from `period_start` to `period_end` (ADR 0006, Ledger)."""
    calendar = cast("list[date]", snapshot.calendar.column("session").to_pylist())
    expected = {s for s in calendar if config.period_start <= s <= config.period_end}
    actual = {row.session for row in ledger_cash}
    missing = sorted(expected - actual)
    unexpected = sorted(actual - expected)
    if missing or unexpected:
        raise RunError(
            f"ledger_cash does not hold one row per session from "
            f"{config.period_start.isoformat()} to {config.period_end.isoformat()}: "
            f"missing {[s.isoformat() for s in missing]}, "
            f"unexpected {[s.isoformat() for s in unexpected]}"
        )


def _check_no_session_after_period_end(config: RunConfig, tables: ResultTables) -> None:
    """Fail with `RunError` if a row of a result table carries a session after `period_end`
    (ADR 0004, Period: an order whose fill slot lies after `period_end` expires "after end
    of period" with `fill_session` None, see `OrderManagement.record_expiry`; #254).

    Every date-valued column of every table counts, so a new table or column is covered.
    """
    late = []
    for table in dataclasses.fields(tables):
        rows = getattr(tables, table.name)
        for column in dataclasses.fields(rows[0]) if rows else ():
            sessions = sorted(
                {
                    v
                    for row in rows
                    if isinstance(v := getattr(row, column.name), date) and v > config.period_end
                }
            )
            if sessions:
                late.append(f"{table.name}.{column.name} {[s.isoformat() for s in sessions]}")
    if late:
        raise RunError(
            f"result tables hold sessions after period_end {config.period_end.isoformat()}: "
            + ", ".join(late)
        )


@dataclass(frozen=True)
class _RoundTripCost:
    """The pipeline's `RoundTripCostFunction`, built from the run's own cost components
    (the instances Portfolio accounting and the backend use; ADR 0008, Wiring)."""

    commission: Commission
    slippage: Slippage
    borrow: Borrow

    def __call__(
        self,
        quantities: Mapping[Instrument, int],
        reference_prices: Mapping[Instrument, Decimal],
        holding_days: int,
    ) -> Decimal:
        # Pre-trade the exit reference price is the entry reference price (the gain is
        # measured separately).
        legs = [
            RoundTripLeg(quantity, reference_prices[instrument], reference_prices[instrument])
            for instrument, quantity in quantities.items()
        ]
        return round_trip_cost(
            self.commission, self.slippage, self.borrow, legs, holding_days
        ).total


def _execute(
    config: RunConfig,
    root: ResolvedDataRoot,
    backend_class: BackendClass,
    run_config_id: str,
    run_id: str,
    provenance: Provenance,
    loaded_at_start: frozenset[str],
    clock: _Clock,
    on_existing_run: OnExistingRun,
    log_path: Path | None,
    trace: frozenset[str],
) -> CompletedRun:
    base = root.runs_dir
    # Only `fail` and `skip` check up front; `verify` meets an existing run result when
    # Persistence renames, which also covers the loser of a race (ADR 0006, Repeat runs).
    existing = None if on_existing_run is OnExistingRun.VERIFY else stored_run_dir(base, run_id)
    if existing is not None:
        if on_existing_run is OnExistingRun.FAIL:
            raise RunError(f"run result {existing} already exists (on_existing_run is fail)")
        _log_outcome(RunOutcome.SKIPPED, read_run_result(existing).fingerprint, existing)
        last_marks, dividends = _analysis_inputs(
            config, read_snapshot(root.snapshot_store, config.snapshot_id)
        )
        return CompletedRun(
            run_id=run_id,
            run_dir=existing,
            performance_metrics=analyse_run(existing, last_marks, dividends),
            outcome=RunOutcome.SKIPPED,
        )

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
        config.initial_capital.amount,
        cast(Commission, commission),
        cast(Borrow, borrow),
        snapshot.split_factors(),
    )
    pipeline = DecisionPipeline(
        strategy_id=entry.id,
        strategy=cast(Strategy, strategy),
        universe=config.instruments,
        portfolio_construction=cast(PortfolioConstruction, portfolio_construction),
        risk_manager=cast(RiskManager, risk_manager),
        order_management=order_management,
        round_trip_cost=_RoundTripCost(
            cast(Commission, commission), cast(Slippage, slippage), cast(Borrow, borrow)
        ),
        initial_capital=config.initial_capital.amount,
        trace=trace,
    )
    check_preconditions(config, snapshot, cast(Strategy, strategy), trace)
    backend.run(config, snapshot, pipeline, accounting, order_management)
    # The code identity covers only what was loaded at run start (decision 4 on #63).
    loaded_during_run = local_modules_loaded_since(loaded_at_start)
    if loaded_during_run:
        raise RunError(
            f"local modules were loaded during the run, after the code identity was "
            f"recorded: {loaded_during_run}; import them before the run starts"
        )

    ledger_cash = accounting.ledger_cash_table()
    _check_ledger_cash(config, snapshot, ledger_cash)

    tables = ResultTables(
        ledger_cash=ledger_cash,
        ledger_positions=accounting.ledger_positions_table(),
        cost_lines=accounting.cost_lines_table(),
        dividend_lines=accounting.dividend_lines_table(),
        orders=order_management.orders_table(),
        fills=order_management.fills_table(),
        audit_records=order_management.audit_records_table(),
        audit_legs=order_management.audit_legs_table(),
        allocations=order_management.allocations_table(),
    )
    _check_no_session_after_period_end(config, tables)

    result = RunResult(
        run_config=config,
        run_config_id=run_config_id,
        run_id=run_id,
        provenance=provenance,
        tables=tables,
        run_metadata=clock.run_metadata(),
    )
    try:
        stored = write_run_result(base, result)
    except FingerprintMismatchError as error:
        log = log_path if log_path is not None else "none (log_file is off)"
        raise RunError(
            f"the results under run ID {run_id} are non-deterministic; neither result can "
            f"be trusted. Differing tables: {', '.join(error.differing_tables)}; stored run "
            f"result: {error.existing}; new result: {error.mismatch_dir}; run log: {log}"
        ) from error
    _log_outcome(stored.outcome, stored.fingerprint, stored.run_dir)
    for kind, (schema, rows) in pipeline.trace_records().items():
        written = store_trace(stored.run_dir, entry.id, kind, schema, rows)
        _logger.info(
            "trace kind %s of strategy %s %s: %s",
            kind,
            entry.id,
            "written" if written else "reused, equal",
            trace_kind_dir(stored.run_dir, entry.id, kind),
        )
    # Analysis reads the stored run result and stores its artifacts, so fresh and stored
    # runs take one path (ADR 0006, Artifacts).
    last_marks, dividends = _analysis_inputs(config, snapshot)
    return CompletedRun(
        run_id=run_id,
        run_dir=stored.run_dir,
        performance_metrics=analyse_run(stored.run_dir, last_marks, dividends),
        outcome=stored.outcome,
    )


def _analysis_inputs(
    config: RunConfig, snapshot: Snapshot
) -> tuple[dict[Instrument, Decimal], dict[tuple[Session, Instrument], Decimal]]:
    """What Analysis needs from the snapshot for the trade list (ADR 0006, Trade list;
    ADR 0008, Wiring): the marks of the last session of the period, by the session loop's
    rule (`mark_prices`, stale marks included), and the cash per share of every dividend
    whose ex-session is in the period (`ex_session_dividends`)."""
    market_data = load_market_data(
        snapshot, config.instruments, config.history_start, config.period_end
    )
    period = [s for s in market_data.sessions if s >= config.period_start]
    marks = {
        instrument: mark.price
        for instrument, mark in mark_prices(data_view(market_data, period[-1])).items()
    }
    dividends = {
        (session, instrument): cash_per_share
        for session in period
        for instrument, cash_per_share in ex_session_dividends(
            data_view(market_data, session)
        ).items()
    }
    return marks, dividends


def _log_outcome(outcome: RunOutcome, fingerprint: str, run_dir: Path) -> None:
    _logger.info("run outcome %s: fingerprint %s, run directory %s", outcome, fingerprint, run_dir)
