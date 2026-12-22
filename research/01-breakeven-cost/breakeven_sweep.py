"""The grid of 72 run configs of the breakeven research and the script that runs it.

The grid varies the strategy's formation lookback, its factor and z-score weighting, the
entry threshold and the cointegration filter around the base run config
`demos/sectors_run_config.toml`. Every grid point runs once at zero commission and zero
slippage. One reference grid point runs a second time with the base commission and a
slippage of 3 bps; the notebook compares the two runs.

Run it from a clean checkout at a committed state, so that every run ID carries one code
identity:

    python research/01-breakeven-cost/breakeven_sweep.py --workers 18

The runs go into the normal data root. A run that exists already is skipped, so an
interrupted sweep resumes. The sweep writes the run index `breakeven_runs.csv` beside this
file: run config IDs and run IDs, no results. This module is the only part of the research
folder that the worker processes import, so a change to the metrics module or the notebook
leaves the run IDs unchanged.
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import itertools
import logging
import sys
import time
from collections.abc import Mapping, Sequence
from concurrent.futures import Future, ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Final, cast

from windtunnel.kernel import ComponentConfig, RunConfig, Session, StrategyEntry
from windtunnel.persistence import read_run_result
from windtunnel.run import (
    OnExistingRun,
    configure_console_logging,
    load_run_config,
    resolve_data_root,
    run,
    run_config_id,
)
from windtunnel.snapshot import read_snapshot

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
BASE_RUN_CONFIG_FILE: Final = REPO_ROOT / "demos" / "sectors_run_config.toml"
INDEX_FILE: Final = Path(__file__).resolve().parent / "breakeven_runs.csv"

FORMATIONS: Final = (126, 252, 504)
FACTOR_KINDS: Final = ("wls", "ols")
Z_KINDS: Final = ("ewm", "rolling")
ENTRY_ZS: Final = ("1", "1.5", "2")
MAX_P_VALUES: Final = ("0.05", "1.0")

# The first session at which the longest formation window is full: the common start of
# every run. Checked against the snapshot's calendar by `check_period_start`.
PERIOD_START: Final = date(2012, 1, 3)
# A cap far above any possible gross exposure (about 11 sectors x 45 pairs x 10000), so no
# signal is vetoed and the trade set does not depend on the order within a session.
MAX_GROSS_EXPOSURE: Final = "100000000"
MAX_PAIRS: Final = 45
# The slippage of the cost run: one-way, in basis points.
SLIPPAGE_BPS: Final = "3"

# The base's shares of the minimum observations in the window, per group: the factor model
# 250 of 252, the hedge 125 of 126 and the z-score 100 of 126; each rounded down.
FACTOR_SHARE: Final = (250, 252)
HEDGE_SHARE: Final = (125, 126)
Z_SHARE: Final = (100, 126)

ROLE_GRID: Final = "grid"
ROLE_COST: Final = "d8_cost"
INDEX_COLUMNS: Final = (
    "label",
    "formation",
    "factor_kind",
    "z_kind",
    "entry_z",
    "max_p_value",
    "role",
    "run_config_id",
    "run_id",
)


@dataclass(frozen=True, slots=True)
class GridPoint:
    """One point of the grid: the five varied parameters."""

    formation: int
    factor_kind: str
    z_kind: str
    entry_z: str
    max_p_value: str

    @property
    def label(self) -> str:
        return (
            f"f{self.formation}-{self.factor_kind}-{self.z_kind}"
            f"-z{self.entry_z}-p{self.max_p_value}"
        )


# The grid point closest to the base run config; its run at the base costs is the check.
REFERENCE: Final = GridPoint(252, "wls", "ewm", "2", "0.05")


@dataclass(frozen=True, slots=True)
class RunItem:
    """One run of the sweep: a label, its grid point, its role and its run config."""

    label: str
    point: GridPoint
    role: str
    config: RunConfig


@dataclass(frozen=True, slots=True)
class IndexRow:
    """One row of the run index."""

    label: str
    point: GridPoint
    role: str
    run_config_id: str
    run_id: str


def load_base_config() -> RunConfig:
    """The base run config `demos/sectors_run_config.toml`."""
    return load_run_config(BASE_RUN_CONFIG_FILE)


def _thaw(value: Any) -> Any:
    """A mutable copy of a frozen run config parameter."""
    if isinstance(value, tuple):
        return [_thaw(v) for v in value]
    if isinstance(value, Mapping):
        return {k: _thaw(v) for k, v in value.items()}
    return value


def window_share(window: int, share: tuple[int, int]) -> int:
    """The minimum observations of a window: its share of the window, rounded down."""
    numerator, denominator = share
    return window * numerator // denominator


def z_window(formation: int) -> int:
    """The z-score window: a quarter of the formation lookback, to the nearest session."""
    return round(formation / 4)


def build_config(base: RunConfig, point: GridPoint, *, cost: bool) -> RunConfig:
    """The run config of `point`: at zero commission and slippage, or with the base
    commission and `SLIPPAGE_BPS` if `cost`. Everything else is the base's."""
    (entry,) = base.strategies
    params = _thaw(entry.params)
    formation = point.formation
    window = z_window(formation)
    factor_model: dict[str, Any] = {
        "kind": point.factor_kind,
        "factors": list(params["factor_model"]["factors"]),
        "return_type": params["factor_model"]["return_type"],
        "lookback": formation,
        "min_observations": window_share(formation, FACTOR_SHARE),
    }
    if point.factor_kind == "wls":
        factor_model["half_life"] = round(formation / 4)
    z_score: dict[str, Any] = {
        "kind": point.z_kind,
        "lookback": window,
        "min_observations": window_share(window, Z_SHARE),
    }
    if point.z_kind == "ewm":
        z_score["half_life"] = round(window / 4)
    params["factor_model"] = factor_model
    params["hedge"] = {
        "kind": params["hedge"]["kind"],
        "fit_on": params["hedge"]["fit_on"],
        "lookback": formation,
        "min_observations": window_share(formation, HEDGE_SHARE),
    }
    params["z_score"] = z_score
    params["pair_selection"]["max_p_value"] = point.max_p_value
    params["pair_selection"]["max_pairs"] = MAX_PAIRS
    params["entry_conditions"] = [
        {"kind": "z_threshold", "entry_z": point.entry_z},
        {"kind": "z_reversal", "min_decline": "0"},
    ]
    strategy = StrategyEntry(entry.id, entry.component, "last_session_of_month", params)  # type: ignore[arg-type]  # str is normalized to RefitSchedule in __post_init__
    if cost:
        commission = base.commission
        slippage = ComponentConfig(base.slippage.component, {"bps": SLIPPAGE_BPS})
    else:
        commission = ComponentConfig(
            base.commission.component, dict.fromkeys(base.commission.params, "0")
        )
        slippage = ComponentConfig(base.slippage.component, {"bps": "0"})
    return dataclasses.replace(
        base,
        period_start=Session(PERIOD_START),
        strategies=(strategy,),
        risk_manager=ComponentConfig(
            base.risk_manager.component,
            {
                "max_gross_exposure": MAX_GROSS_EXPOSURE,
                "max_intent_gross_notional": base.risk_manager.params["max_intent_gross_notional"],
            },
        ),
        commission=commission,
        slippage=slippage,
    )


def grid_points() -> list[GridPoint]:
    """The 72 grid points, formation slowest."""
    return [
        GridPoint(*values)
        for values in itertools.product(FORMATIONS, FACTOR_KINDS, Z_KINDS, ENTRY_ZS, MAX_P_VALUES)
    ]


def grid(base: RunConfig) -> list[tuple[GridPoint, RunConfig]]:
    """The 72 run configs at zero commission and zero slippage."""
    return [(point, build_config(base, point, cost=False)) for point in grid_points()]


def run_items(base: RunConfig) -> list[RunItem]:
    """The 73 runs of the sweep: the 72 grid runs, then the reference run with costs."""
    items = [RunItem(p.label, p, ROLE_GRID, c) for p, c in grid(base)]
    items.append(
        RunItem(
            f"{REFERENCE.label}-cost",
            REFERENCE,
            ROLE_COST,
            build_config(base, REFERENCE, cost=True),
        )
    )
    return items


def common_period_start(calendar: Sequence[date], longest_formation: int) -> date:
    """The first session with a full formation window: the one after `longest_formation`
    return sessions, that is the session with index `longest_formation` of the calendar."""
    return calendar[longest_formation]


def check_period_start(base: RunConfig) -> None:
    """Fail unless `PERIOD_START` is the first session with a full longest formation
    window in the base run config's snapshot."""
    root = resolve_data_root()
    snapshot = read_snapshot(root.snapshot_store, base.snapshot_id)
    calendar = cast("list[date]", snapshot.calendar.column("session").to_pylist())
    expected = common_period_start(calendar, max(FORMATIONS))
    if expected != PERIOD_START:
        raise RuntimeError(
            f"the first session with a full {max(FORMATIONS)}-return window is {expected}, "
            f"not {PERIOD_START}"
        )


def write_index(path: Path, rows: Sequence[IndexRow]) -> None:
    """Write the run index: one row per run, IDs only."""
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(INDEX_COLUMNS)
        for row in rows:
            p = row.point
            writer.writerow(
                [
                    row.label,
                    p.formation,
                    p.factor_kind,
                    p.z_kind,
                    p.entry_z,
                    p.max_p_value,
                    row.role,
                    row.run_config_id,
                    row.run_id,
                ]
            )


def read_index(path: Path) -> list[IndexRow]:
    """Read the run index written by `write_index`."""
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != INDEX_COLUMNS:
            raise ValueError(f"{path}: columns {reader.fieldnames} are not {INDEX_COLUMNS}")
        return [
            IndexRow(
                label=r["label"],
                point=GridPoint(
                    int(r["formation"]),
                    r["factor_kind"],
                    r["z_kind"],
                    r["entry_z"],
                    r["max_p_value"],
                ),
                role=r["role"],
                run_config_id=r["run_config_id"],
                run_id=r["run_id"],
            )
            for r in reader
        ]


def check_index(rows: Sequence[IndexRow], base: RunConfig) -> None:
    """Fail naming the first run whose run config ID differs from the one the grid gives
    for its point and role, or if the index lacks a run of the sweep."""
    expected = {item.label: run_config_id(item.config) for item in run_items(base)}
    found = {row.label for row in rows}
    if found != set(expected) or len(rows) != len(expected):
        missing = sorted(set(expected) - found)
        raise ValueError(f"the index does not hold the 73 runs of the sweep; missing {missing}")
    for row in rows:
        if row.run_config_id != expected[row.label]:
            raise ValueError(
                f"{row.label}: the index has run config ID {row.run_config_id}, the grid "
                f"gives {expected[row.label]}"
            )


@dataclass(frozen=True, slots=True)
class Completed:
    """What a worker returns for one run."""

    label: str
    run_id: str
    code_identity: str
    reproducible: bool
    seconds: float


def _init_worker() -> None:
    # The console shows WARNING and above; the run log of each run holds the INFO lines.
    configure_console_logging(logging.WARNING)


def task_args(item: RunItem) -> tuple[str, GridPoint, bool]:
    """What a worker receives for one run: plain values, since a run config does not pickle;
    the worker rebuilds the run config from the base file."""
    return item.label, item.point, item.role == ROLE_COST


def run_one(label: str, point: GridPoint, cost: bool) -> Completed:
    """Run one run config in this process; a stored run of the same run ID is skipped."""
    started = time.monotonic()
    config = build_config(load_base_config(), point, cost=cost)
    completed = run(config, on_existing_run=OnExistingRun.SKIP)
    stored = read_run_result(completed.run_dir)
    code_identity = stored.provenance["code_identity"]
    if not isinstance(code_identity, str):
        raise RuntimeError(f"{label}: no code identity in the stored provenance")
    return Completed(
        label, completed.run_id, code_identity, stored.reproducible, time.monotonic() - started
    )


def sweep(base: RunConfig, workers: int) -> list[IndexRow]:
    """Run all runs of the sweep in `workers` processes and return the index rows.

    Stops at the first run whose code identity differs from the first completed run's, or
    that is not reproducible, and at the first failed run.
    """
    items = run_items(base)
    by_label = {item.label: item for item in items}
    results: dict[str, Completed] = {}
    started = time.monotonic()
    with ProcessPoolExecutor(max_workers=workers, initializer=_init_worker) as pool:
        futures: dict[Future[Completed], str] = {
            pool.submit(run_one, *task_args(item)): item.label for item in items
        }
        try:
            for future in as_completed(futures):
                done = future.result()
                results[done.label] = done
                first = next(iter(results.values()))
                if done.code_identity != first.code_identity:
                    raise RuntimeError(
                        f"{done.label}: code identity {done.code_identity} differs from "
                        f"{first.label}: {first.code_identity}"
                    )
                if not done.reproducible:
                    raise RuntimeError(f"{done.label}: the run is not reproducible")
                print(
                    f"[{time.monotonic() - started:7.0f} s] {len(results)}/{len(items)} "
                    f"{done.label} {done.run_id[:12]} ({done.seconds:.0f} s)",
                    flush=True,
                )
        except BaseException:
            pool.shutdown(wait=False, cancel_futures=True)
            raise
    return [
        IndexRow(
            item.label,
            item.point,
            item.role,
            run_config_id(item.config),
            results[item.label].run_id,
        )
        for item in (by_label[i.label] for i in items)
    ]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the 73 runs of the breakeven sweep.")
    parser.add_argument(
        "--workers", type=int, required=True, help="number of worker processes (no default)"
    )
    args = parser.parse_args(argv)
    if args.workers < 1:
        parser.error("--workers must be at least 1")
    base = load_base_config()
    check_period_start(base)
    rows = sweep(base, args.workers)
    write_index(INDEX_FILE, rows)
    print(f"index written: {INDEX_FILE} ({len(rows)} runs)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
